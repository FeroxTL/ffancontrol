#!/usr/bin/env python3
"""Fan control for Lenovo ThinkBook G-series (verified on 14 G2 ITL / 20VD).

Interface notes (verified on this machine):

  * /proc/acpi/ibm/fan -- provided by thinkpad_acpi with fan_control=Y.
        *write*  works: "level 0".."level 7" (7 = maximum), "auto" returns
                 control to the EC.
        *read*   fails with ENXIO, because the EC does not implement the ACPI
                 FAN status method.  That is why `cat /proc/acpi/ibm/fan` and
                 fan1_input return "no such device or address".
    => the current fan level can NOT be read back, so the last applied level is
       kept in a state file (tmpfs) to implement hysteresis.

  * /sys/bus/platform/drivers/thinkpad_hwmon/fan_watchdog is 0 here, so a
    written level persists until suspend/reboot.  If a watchdog is ever active,
    this script warns: the timer interval must stay below it.

  * Fallback: /sys/bus/platform/devices/VPC2004:00/fan_mode (ideapad_laptop),
    0 = EC auto, 1 = full speed.  Used only if the /proc write fails.

Usage:
    ffancontrol.py                 # apply the level for the current temperature
    ffancontrol.py --dry-run       # report only, no writes
    ffancontrol.py --status        # print temperature / level / watchdog
    ffancontrol.py --level 5       # force a level
    ffancontrol.py --auto          # give control back to the EC
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path
from time import sleep
from typing import Final

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s",
    handlers=[logging.StreamHandler()],
)
logger = logging.getLogger(__name__)

# --- EC fan interface (thinkpad_acpi) --------------------------------------
FAN_PATH: Final[Path] = Path('/proc/acpi/ibm/fan')
WATCHDOG_PATH: Final[Path] = Path('/sys/bus/platform/drivers/thinkpad_hwmon/fan_watchdog')

# --- fallback EC interface (ideapad_laptop) --------------------------------
FAN_MODE_PATH: Final[Path] = Path('/sys/bus/platform/devices/VPC2004:00/fan_mode')

HWMON_ROOT: Final[Path] = Path('/sys/class/hwmon')
THERMAL_ROOT: Final[Path] = Path('/sys/class/thermal')

# The level cannot be read back from the EC, remember it here (tmpfs:
# forgotten on reboot, which matches the EC falling back to "auto").
STATE_PATH: Final[Path] = Path('/run/ffancontrol.level')

# (upper temperature bound, fan level); above the last bound -> level 7.
CURVE: Final[tuple[tuple[float, int], ...]] = (
    (35.0, 1),   # level 0 stops the fan completely: never do it on this chassis
    (40.0, 2),
    (45.0, 3),
    (50.0, 4),
    (55.0, 5),
    (60.0, 6),
)
MAX_LEVEL: Final[int] = 7
HYSTERESIS: Final[float] = 4.0  # °C before the level may go down again

SAMPLES: Final[int] = 10
SAMPLE_DELAY: Final[float] = 0.05


def _sample(path: Path) -> float:
    """Read a millidegree sensor a few times and return the average in Celsius."""
    values: list[int] = []
    for _ in range(SAMPLES):
        values.append(int(path.read_text()))
        sleep(SAMPLE_DELAY)
    return sum(values) / len(values) / 1000.0


def read_package_temp() -> float:
    """Average CPU package temperature in Celsius.

    coretemp (Package id 0) is the real hot spot; the ACPI TCPU zone lags
    several degrees behind it, so it is only used as a fallback.
    """
    for hwmon in sorted(HWMON_ROOT.glob('hwmon*')):
        try:
            if (hwmon / 'name').read_text().strip() != 'coretemp':
                continue
            return _sample(hwmon / 'temp1_input')
        except OSError:
            continue

    for zone in sorted(THERMAL_ROOT.glob('thermal_zone*')):
        try:
            if not (zone / 'type').read_text().strip().startswith('TCPU'):
                continue
            return _sample(zone / 'temp')
        except OSError:
            continue

    raise RuntimeError('No CPU temperature sensor found')


def curve_level(temp: float) -> int:
    """Level requested by the curve alone, without hysteresis."""
    for bound, level in CURVE:
        if temp <= bound:
            return level
    return MAX_LEVEL


def bound_of(level: int) -> float:
    """Upper temperature bound of a level (used for the downward decision)."""
    for bound, lvl in CURVE:
        if lvl == level:
            return bound
    return CURVE[-1][0]


def choose_level(temp: float, last: int | None) -> int:
    """Curve plus hysteresis: go up freely, go down only when clearly cooler."""
    level = curve_level(temp)
    if last is None or level >= last:
        return level
    if temp <= bound_of(level) - HYSTERESIS:
        return level
    return last


def read_last_level() -> int | None:
    try:
        return int(STATE_PATH.read_text().strip())
    except (OSError, ValueError):
        return None


def write_level(level: int) -> None:
    with FAN_PATH.open('w') as f:
        f.write(f'level {level}\n')
    try:
        STATE_PATH.write_text(f'{level}\n')
    except OSError as exc:
        logger.warning('Cannot persist level state: %s', exc)


def write_auto() -> bool:
    """Hand fan control back to the EC.

    Returns False only if neither interface accepted the request.
    """
    try:
        with FAN_PATH.open('w') as f:
            f.write('auto\n')
    except OSError as exc:
        logger.error('Write to %s failed (%s), falling back to fan_mode', FAN_PATH, exc)
        if not fallback_full_speed(False):
            return False
    try:
        STATE_PATH.unlink(missing_ok=True)
    except OSError:
        pass
    return True


def read_watchdog() -> int:
    try:
        return int(WATCHDOG_PATH.read_text().strip())
    except (OSError, ValueError):
        return 0


def main() -> int:
    parser = argparse.ArgumentParser(description='ThinkBook 14 G2 ITL fan control')
    parser.add_argument('--dry-run', action='store_true', help='do not write to sysfs/proc')
    parser.add_argument('--status', action='store_true', help='print state and exit')
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--level', type=int, choices=range(0, 8), help='force fan level 0..7')
    group.add_argument('--auto', action='store_true', help='return control to the EC')
    args = parser.parse_args()

    if not FAN_PATH.exists():
        logger.error('Fan interface not found: %s', FAN_PATH)
        return 1

    last = read_last_level()
    watchdog = read_watchdog()

    try:
        temp = read_package_temp()
    except RuntimeError as exc:
        logger.error('%s -- fail-safe: forcing level %d', exc, MAX_LEVEL)
        if not args.dry_run:
            write_level(MAX_LEVEL)
        return 1

    logger.info(
        'CPU package: %.1f C, last level: %s, fan_watchdog: %ss',
        temp, 'unknown' if last is None else last, watchdog,
    )

    if args.status:
        return 0

    if 0 < watchdog < 30:
        logger.warning(
            'fan_watchdog is %ss: the level has to be re-asserted before it '
            'expires, or the EC takes the fan back. Disable it with: '
            'echo 0 | sudo tee %s', watchdog, WATCHDOG_PATH,
        )

    if args.auto:
        if args.dry_run:
            logger.info('[dry-run] would hand fan control back to the EC')
            return 0
        if write_auto():
            logger.info('Fan control returned to the EC')
            return 0
        logger.error('Could not hand fan control back to the EC')
        return 1

    target = args.level if args.level is not None else choose_level(temp, last)

    # With an active watchdog the EC silently reverts to its own curve unless the
    # level is written again before the timeout, so a no-op is only safe when the
    # watchdog is disabled (write_level() re-arms it otherwise).
    if target == last and not watchdog:
        return 0

    if args.dry_run:
        logger.info('[dry-run] would set level %s -> %s', last, target)
        return 0

    try:
        write_level(target)
    except OSError as exc:
        logger.error('Write to %s failed (%s), falling back to fan_mode', FAN_PATH, exc)
        return 0 if fallback_full_speed(target >= 5) else 1

    if target == last:
        logger.info('Fan level re-asserted: %s (fan_watchdog=%ss)', target, watchdog)
    else:
        logger.info('Fan level set: %s -> %s', 'unknown' if last is None else last, target)
    return 0


def fallback_full_speed(on: bool) -> bool:
    """Last resort: switch the ideapad EC between auto and full speed."""
    try:
        FAN_MODE_PATH.write_text('1\n' if on else '0\n')
        return True
    except OSError as exc:
        logger.error('Fallback fan_mode write failed: %s', exc)
        return False


if __name__ == '__main__':
    sys.exit(main())

