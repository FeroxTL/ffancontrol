# Lenovo ThinkBook G-series fan speed control

Sets the fan level from the CPU temperature. Developed and verified on a
**ThinkBook 14 G2 ITL (20VD, i3-1115G4, BIOS F8CN59WW)** under Debian with
kernel 6.12, should work on other ThinkBook / IdeaPad models with the same EC.

## How it works

The fan is driven by the embedded controller (EC) through `thinkpad_acpi`
(`fan_control=Y`):

* **writing** a level works — `level 0` … `level 7` (7 = maximum) and `auto`
  (hand control back to the EC) are written to `/proc/acpi/ibm/fan`;
* **reading** does not work — the EC implements no ACPI `FAN` status method, so
  `cat /proc/acpi/ibm/fan`, `fan1_input` and `sensors` report
  `ENXIO` / `N/A`. The tachometer and PWM duty cycle are not exposed either.

Consequences the script has to deal with:

1. The current level cannot be read back, so the last applied level is stored in
   `/run/ffancontrol.level` (tmpfs — forgotten on reboot, exactly like the EC
   falling back to `auto`).
2. Hysteresis (4 °C) is applied against that stored level, so the fan does not
   flap between two levels on every timer tick.
3. If the temperature cannot be read at all, the script fails safe by forcing
   level 7 instead of "almost idle".
4. `/sys/bus/platform/drivers/thinkpad_hwmon/fan_watchdog` is a **timeout in
   seconds, not a fan level**: with a non-zero value the EC silently reverts to its
   own curve when no new command arrives within that time. The installer writes 0
   (disabled — already the default here), and with an active watchdog the script
   re-asserts the level on every tick, because a "nothing changed, skip the write"
   optimisation would otherwise let the watchdog expire. `fan_mode` of
   `ideapad_laptop` (`/sys/bus/platform/devices/VPC2004:00/fan_mode`, 0 = auto,
   1 = full speed) is the fallback if the `/proc` write ever fails.

Temperature source: `coretemp` → `Package id 0` (the real hot spot). The ACPI
`TCPU` thermal zone lags 3–6 °C behind it and is used only as a fallback.

## Fan curve

| CPU package | Fan level |
|---|---|
| ≤ 35 °C | 1 |
| ≤ 40 °C | 2 |
| ≤ 45 °C | 3 |
| ≤ 50 °C | 4 |
| ≤ 55 °C | 5 |
| ≤ 60 °C | 6 |
| above | 7 |

Level 0 stops the fan on this chassis and is never used. The curve lives in
`CURVE` / `MAX_LEVEL` / `HYSTERESIS` at the top of `ffancontrol.py`.

## Installation

```sh
./install.sh
```

The script is copied to `/usr/local/bin/ffancontrol.py`, the units to
`/etc/systemd/system/`, and `fan_watchdog` is set to 0 so a written fan level
stays in effect until suspend/reboot.

## Uninstallation

```sh
./uninstall.sh
```

The service and the timer are stopped and disabled, the fan is handed back to the
EC (`echo auto > /proc/acpi/ibm/fan`, falling back to
`VPC2004:00/fan_mode = 0`), and only then the script, the units and
`/run/ffancontrol.level` are removed.

## Manual use

```sh
ffancontrol.py --status        # temperature, last applied level, fan watchdog
sudo ffancontrol.py --dry-run  # what the script would do, no writes
sudo ffancontrol.py --level 7  # force maximum
sudo ffancontrol.py --auto     # give control back to the EC
cat /run/ffancontrol.level     # level the daemon has applied
```

## Testing

```sh
# terminal 1 - watch the package temperature and the applied level
watch -n1 'echo "pkg: $(($(cat /sys/class/hwmon/hwmon8/temp1_input)/1000)) C \
level: $(cat /run/ffancontrol.level 2>/dev/null)"'

# terminal 2 - load all 4 threads for 5 minutes
for i in 1 2 3 4; do yes > /dev/null & done
sleep 300; kill %1 %2 %3 %4
```

Expected: ~45–60 °C idle, ~90–96 °C under full load with the stock PL1 = 35 W
(the chip is a 15 W part, so the firmware allows it to run far above its TDP).
The fan should step 3 → 4 → 5 → … → 7 within the first minute and stay at 7.

## The chassis is hot even at fan level 7

If the fan is already at 7 and the package still sits at ~96 °C, the fan control
is not the bottleneck. Heat can only leave through
**die → paste → copper base → heat pipe → fin stack → air**, so a barely warm
exhaust at full speed means the air never picks the watts up:

1. **Fin stack clogged** with compacted dust — the air bypasses the fins. Blow it
   through from the inside until light passes; cleaning the fan blades only is
   not enough.
2. **Thermal paste pumped out / dried** — a thin liquid paste on a small die is
   gone in 6–12 months. Honeywell PTM7950 (phase change) or Thermalright Heilos
   lasts; a normal paste does not.
3. **Dead heat pipe** — measure the pipe at the die and at the fins under load:
   25–30 °C difference means the pipe lost its working fluid; the whole heatsink
   assembly has to be replaced.
4. **VRM/SSD thermal pads** torn or missing, foam ducts around the fan decayed.
5. **Power limits** — the firmware here allows PL1 = 35 W / PL2 = 51 W on a 15 W
   part (`/sys/class/powercap/intel-rapl:0/constraint_*_power_limit_uw`), which no
   ThinkBook heatsink can dissipate. Lowering them fixes the temperature but costs
   performance, so this project deliberately does not touch them.
6. Bottom intake blocked (bed, blanket, knees) — a 2–3 cm stand gives 5–8 °C.
7. Check for a newer BIOS/EC for the model; EC fan tables are patched there.

Quick check of the thermal path: if switching the fan from `auto` to `--level 7`
drops the package by only 3–5 °C, the problem is the die-to-fins contact, not the
airflow.
