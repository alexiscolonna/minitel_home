#!/bin/bash
# Run on your computer: copy the project to the Pi and install it.
#   ./deploy.sh user@raspberrypi.local
set -e
target=${1:?usage: ./deploy.sh user@raspberrypi.local}
cd "$(dirname "$0")"
files="minitel_home.py minitel-home.service install.sh config.example.json"
# Your config.json is copied only if you have one here.
[ -f config.json ] && files="$files config.json"
ssh "$target" 'mkdir -p minitel-home'
scp $files "$target:minitel-home/"
ssh -t "$target" 'bash minitel-home/install.sh'
