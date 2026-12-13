#!/bin/bash
set -euo pipefail  # stop on error, undefined vars, or a failed step in a pipe

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$SCRIPT_DIR/config.sh"

# Fail fast with a clear message instead of a raw "permission denied" from
# the docker CLI if the current user isn't in the `docker` group yet.
if ! $DOCKER info >/dev/null 2>&1; then
  echo "Error: can't talk to the Docker daemon as $(whoami)." >&2
  echo "Add yourself to the docker group and re-login: sudo usermod -aG docker \$USER" >&2
  exit 1
fi

# Fail fast with a clear message instead of a confusing "no such image" from
# docker run further down.
if ! $DOCKER image inspect "${IMAGE_NAME}:${IMAGE_TAG}" >/dev/null 2>&1; then
  echo "Error: image ${IMAGE_NAME}:${IMAGE_TAG} not found. Run ./build.sh first." >&2
  exit 1
fi

# Allow the container to use the host's X server, if xhost is available.
if command -v xhost >/dev/null 2>&1; then
  xhost +local:docker >/dev/null
else
  echo "Warning: xhost not found — GUI apps in the container may not be able to reach the X server." >&2
fi

# Remove any existing container so we can recreate it with fresh device access.
$DOCKER rm -f "$CONTAINER_NAME" >/dev/null 2>&1 || true

# Resolve the host Xauthority file rather than hardcoding a path — works
# regardless of which host user runs this script.
XAUTH_HOST="${XAUTHORITY:-$HOME/.Xauthority}"
if [ ! -f "$XAUTH_HOST" ]; then
  echo "Warning: $XAUTH_HOST not found — GUI apps in the container may fail to authenticate with X." >&2
fi

# Resolve the pulse socket dir the same way, and warn instead of silently
# bind-mounting a path that doesn't exist (Docker would create it as an
# empty directory and audio would fail with a confusing error later).
PULSE_DIR="/run/user/$(id -u)/pulse"
if [ ! -d "$PULSE_DIR" ]; then
  echo "Warning: $PULSE_DIR not found — is PulseAudio running on the host? Audio may not work." >&2
fi

# Build device flags dynamically for anything connected right now.
# nullglob makes an unmatched pattern (e.g. no /dev/ttyUSB*) expand to
# nothing instead of the literal glob string, so no per-device -e check needed.
shopt -s nullglob
DEVICE_FLAGS=()
for dev in /dev/ttyUSB* /dev/ttyACM* /dev/ttyAMA* /dev/serial* /dev/video*; do
  DEVICE_FLAGS+=(--device="$dev")
done
shopt -u nullglob

# USB mic (and any other ALSA hardware) lives under /dev/snd.
if [ -e /dev/snd ]; then
  DEVICE_FLAGS+=(--device=/dev/snd)
fi

# Joystick / gamepad (joy_node reads /dev/input/js* and event*).
# Bind-mount the folder (not --device) so a controller switched on AFTER the
# container started still appears inside it; the cgroup rule allows all input
# devices (char major 13). --device would only copy the devices present now.
# SDL_JOYSTICK_DISABLE_UDEV=1 (set below) makes joy_node watch /dev/input itself:
# there is no udev in the container, so it would never hear of a late controller.
if [ -d /dev/input ]; then
  DEVICE_FLAGS+=(-v /dev/input:/dev/input --device-cgroup-rule="c 13:* rmw")
else
  echo "Warning: /dev/input not found — joystick won't be available in the container." >&2
fi

# Pi GPU (vc4/v3d) so RViz can use hardware rendering instead of llvmpipe.
if [ -d /dev/dri ]; then
  DEVICE_FLAGS+=(--device=/dev/dri)
else
  echo "Warning: /dev/dri not found — RViz will fall back to software rendering." >&2
fi

if [ "${#DEVICE_FLAGS[@]}" -eq 0 ]; then
  echo "Warning: no matching devices found under /dev (serial/video/audio/input/dri) — container will start without hardware access." >&2
fi

# Per-robot config (arm_params.yaml, camera calibration, etc.) — NOT baked
# into the image, so different robots can use the same image without a
# rebuild. Override the folder with CONFIG_DIR=/some/path ./run.sh. If it's
# missing, the arm node just falls back to its built-in defaults (a
# warning, not a hard failure).
CONFIG_DIR="${CONFIG_DIR:-$SCRIPT_DIR/robot-config}"
if [ ! -d "$CONFIG_DIR" ]; then
  echo "Warning: $CONFIG_DIR not found — creating it empty; the arm node will use built-in default values until you add arm_params.yaml." >&2
  mkdir -p "$CONFIG_DIR"
fi

# Grant the container's non-root "armbot" user access to the hardware groups
# it needs, instead of relying on running as root: dialout (serial), video
# (cameras), audio/plugdev (ALSA hardware).
GROUP_FLAGS=(--group-add dialout --group-add video --group-add audio --group-add plugdev)

# "input" (joystick) and "render" (GPU) may not exist by name inside the
# image, so pass the host's numeric GIDs. This works regardless of the
# container's /etc/group.
for grp in input render; do
  gid="$(getent group "$grp" | cut -d: -f3 || true)"
  if [ -n "$gid" ]; then
    GROUP_FLAGS+=(--group-add "$gid")
  else
    echo "Warning: host group '$grp' not found — related devices may be inaccessible." >&2
  fi
done

# Recreate the container with X11, devices, audio, and networking attached.
$DOCKER run -dit \
  --name "$CONTAINER_NAME" \
  --network host \
  --restart unless-stopped \
  -e DISPLAY="${DISPLAY:-:0}" \
  -v /tmp/.X11-unix:/tmp/.X11-unix \
  -v "$XAUTH_HOST":/home/armbot/.Xauthority \
  -v "$PULSE_DIR":/run/user/"$(id -u)"/pulse \
  -e PULSE_SERVER=unix:/run/user/"$(id -u)"/pulse/native \
  -e SDL_JOYSTICK_DISABLE_UDEV=1 \
  -v "$CONFIG_DIR":/home/armbot/armbot/robot-config:ro \
  "${DEVICE_FLAGS[@]}" \
  "${GROUP_FLAGS[@]}" \
  "${IMAGE_NAME}:${IMAGE_TAG}" \
  tail -f /dev/null

echo "Started $CONTAINER_NAME. Attach with:"
echo "  $DOCKER exec -it $CONTAINER_NAME bash"