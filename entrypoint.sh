#!/bin/bash
set -e

# Bring in the same environment the interactive .bashrc sets up (ROS 2,
# workspace overlay, venv, DDS config), since this script runs as PID 1 and
# doesn't source .bashrc the way an interactive login shell would.
source /opt/ros/jazzy/setup.bash
source /home/armbot/armbot/install/setup.bash
source /home/armbot/armbot/venv/bin/activate
export ROS_DOMAIN_ID=0
export RMW_IMPLEMENTATION=rmw_cyclonedds_cpp

APP_DIR="/home/armbot/armbot/src/robox_robotic_arm_GUI"
SESSION="armbot_app"

# Kill any stale session left over from a previous `docker start` of the
# same container, so we always start clean.
tmux kill-session -t "$SESSION" 2>/dev/null || true

# Make the USB composite device the default ALSA microphone.
# Card order/name isn't guaranteed to be stable across reboots or when other
# USB audio devices are attached, so detect its card index dynamically
# instead of hardcoding "CARD=Device". Retry briefly in case USB audio is
# still enumerating right after container start (the device was already
# passed in via --device in run.sh, so this should normally resolve fast).
#
# MIC_EXCLUDE exists because some webcams/camera mics (e.g. the Fantec
# camera here) also report themselves generically as a "USB Composite
# Device", so MIC_MATCH alone can't tell them apart — adjust both patterns
# below to match the output of `arecord -l` on your hardware if needed.
MIC_MATCH="composite"
MIC_EXCLUDE="fantec"

MIC_CARD=""
for _ in 1 2 3 4 5; do
  MIC_CARD="$(arecord -l 2>/dev/null | grep -i "$MIC_MATCH" | grep -vi "$MIC_EXCLUDE" | head -n1 | sed -n 's/^card \([0-9]\+\):.*/\1/p')"
  [ -n "$MIC_CARD" ] && break
  sleep 1
done

if [ -n "$MIC_CARD" ]; then
  echo "[entrypoint] Setting USB Composite Device (ALSA card $MIC_CARD) as default mic"
  cat > /home/armbot/.asoundrc <<EOF
pcm.!default {
    type asym

    capture.pcm {
        type plug
        slave.pcm "hw:$MIC_CARD,0"
    }

    playback.pcm {
        type pulse
    }
}

ctl.!default {
    type hw
    card $MIC_CARD
}
EOF
else
  echo "[entrypoint] Warning: no USB Composite Device mic found — leaving default ALSA mic as-is." >&2
fi

# Launch the GUI app inside a detached tmux session. If main.py exits or
# crashes, the pane stays open (rather than the session silently dying) so
# `tmux attach` still shows the error output.
tmux new-session -d -s "$SESSION" -c "$APP_DIR" \
  "python3 main.py; echo; echo '[armbot_app] main.py exited — press Enter to close this pane.'; read"

echo "[entrypoint] Started tmux session '$SESSION' running main.py in $APP_DIR"
echo "[entrypoint] Attach with: docker exec -it <container> tmux attach -t $SESSION"

# Hand off to whatever CMD the container was started with (run.sh passes
# "tail -f /dev/null") so that stays the container's foreground process,
# keeping it alive independently of the tmux session above.
exec "$@"
