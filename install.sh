#!/bin/bash

set -e

echo "Installing ffancontrol..."

# Copy the script
sudo cp ffancontrol.py /usr/local/bin/ffancontrol.py
sudo chmod +x /usr/local/bin/ffancontrol.py

# Install the systemd units
sudo cp systemd/ffancontrol.service /etc/systemd/system/ffancontrol.service
sudo cp systemd/ffancontrol.timer /etc/systemd/system/ffancontrol.timer

# Reload systemd and enable the service
sudo systemctl daemon-reexec
sudo systemctl daemon-reload
sudo systemctl enable ffancontrol.service
sudo systemctl enable ffancontrol.timer

# Hand control of the fan to ffancontrol and keep it there.
# NB: this writes the fan *watchdog timeout* (seconds), not a fan level.  With a
# non-zero watchdog the EC silently reverts to its own curve after that timeout,
# so 0 = no watchdog = the level written by ffancontrol stays until suspend.
# 0 is already the default on this EC, the write only makes sure of it.
echo 0 | sudo tee /sys/bus/platform/drivers/thinkpad_hwmon/fan_watchdog > /dev/null ||
    echo "Note: could not write fan_watchdog, keeping its current value."

# Optional: start ffancontrol if not done
sudo systemctl start ffancontrol.service
sudo systemctl start ffancontrol.timer

echo "Installation complete."
echo
echo "Current state:"
/usr/local/bin/ffancontrol.py --status || true

