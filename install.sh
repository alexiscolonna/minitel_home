#!/bin/bash
# Run on the Raspberry Pi, from the folder that holds the program.
set -e
dir=$(cd "$(dirname "$0")" && pwd)
user=$(id -un)

if ! python3 -c 'import serial' 2>/dev/null; then
    sudo apt-get update
    sudo apt-get install -y python3-serial
fi
sudo usermod -aG dialout "$user"

[ -f "$dir/config.json" ] || cp "$dir/config.example.json" "$dir/config.json"
chmod 600 "$dir/config.json"   # it holds your API key

sed -e "s#__USER__#$user#" -e "s#__DIR__#$dir#" "$dir/minitel-home.service" |
    sudo tee /etc/systemd/system/minitel-home.service >/dev/null
sudo systemctl daemon-reload
sudo systemctl enable minitel-home
sudo systemctl restart minitel-home

echo "Installed. Settings: $dir/config.json"
echo "After editing them: sudo systemctl restart minitel-home"
ls /dev/ttyUSB0 >/dev/null 2>&1 || echo "WARNING: no serial cable found on /dev/ttyUSB0"
