#!/bin/bash

set -e  # stop if any command fails

source /opt/ros/jazzy/setup.bash
source ~/armbot/install/setup.bash

cd ~/armbot/src/robox_robotic_arm_GUI || exit

exec python3 main.py

