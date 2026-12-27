#!/bin/bash
# Sets up everything for the simulated flights on Ubuntu 24.04. Downloads and builds the PX4 autopilot.
set -euo pipefail
cd "$(dirname "$0")"
folder="$PWD"
while [ "$folder" != / ]; do
    if [ $((0$(stat -c %a "$folder") & 5)) -ne 5 ]; then
        echo "Other accounts cannot read $folder. Move the code, for example to /opt/drone-safety-gate." >&2
        exit 1
    fi
    folder="$(dirname "$folder")"
done
sudo apt-get update
sudo apt-get install -y git cmake ninja-build build-essential python3-venv bc util-linux
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt empy==3.3.4 pyros-genmsg kconfiglib jinja2 pyyaml jsonschema \
    packaging toml future lxml numpy
[ -d px4 ] || git clone --depth 1 -b v1.18.0 https://github.com/PX4/PX4-Autopilot.git px4
cd px4
git submodule update --init --recursive --depth 1 --jobs 8 src/modules/mavlink/mavlink src/drivers/gps/devices \
    src/lib/crypto src/lib/events/libevents src/modules/uxrce_dds_client/Micro-XRCE-DDS-Client \
    src/modules/uxrce_dds_client/Micro-XRCE-DDS-Client-v3 src/lib/cdrstream/cyclonedds src/lib/cdrstream/rosidl \
    src/lib/heatshrink/heatshrink src/lib/rl_tools/rl_tools src/modules/mc_raptor/blob
PATH="$PWD/../.venv/bin:$PATH" make px4_sitl_sih
