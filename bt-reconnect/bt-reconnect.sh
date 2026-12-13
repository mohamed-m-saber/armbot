#!/bin/bash
# Reconnects trusted Bluetooth audio devices (speakers, headphones) when they are
# switched on. Game controllers reconnect by themselves (press the PS button).
INTERVAL="${INTERVAL:-30}"

is_audio() {
  bluetoothctl info "$1" 2>/dev/null | grep -qE 'Icon: audio-|UUID: Audio Sink'
}

while true; do
  bluetoothctl devices Trusted 2>/dev/null | awk '{print $2}' | while read -r mac; do
    [ -n "$mac" ] || continue
    is_audio "$mac" || continue
    if ! bluetoothctl info "$mac" | grep -q 'Connected: yes'; then
      if timeout 15 bluetoothctl connect "$mac" >/dev/null 2>&1 || \
         bluetoothctl info "$mac" | grep -q 'Connected: yes'; then
        echo "connected $mac"
      fi
    fi
  done
  sleep "$INTERVAL"
done
