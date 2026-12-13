#!/bin/bash
set -euo pipefail  # stop on error, undefined vars, or a failed step in a pipe

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

DESKTOP_DIR="$HOME/Desktop"
APPS_DIR="$HOME/.local/share/applications"

if [ ! -f "$SCRIPT_DIR/armbot.desktop" ] || [ ! -f "$SCRIPT_DIR/robox_icon.png" ]; then
  echo "Error: run this from the folder containing armbot.desktop and robox_icon.png." >&2
  exit 1
fi

# Where the project (run.sh, build.sh, etc.) actually lives. Priority:
#   1. Explicit override: PROJECT_DIR=/some/path ./install-shortcut.sh
#   2. This script's own folder, if run.sh is sitting right next to it
#      (the common case — you cloned the repo and ran the installer from it)
#   3. Fall back to ~/armbot_docker
if [ -n "${PROJECT_DIR:-}" ]; then
  : # explicit override, use as-is
elif [ -f "$SCRIPT_DIR/run.sh" ]; then
  PROJECT_DIR="$SCRIPT_DIR"
else
  PROJECT_DIR="$HOME/armbot_docker"
fi

if [ ! -f "$PROJECT_DIR/run.sh" ]; then
  echo "Error: $PROJECT_DIR/run.sh not found." >&2
  echo "  Detected home: $HOME  |  user: $(whoami)" >&2
  echo "  Either clone/copy the project to $PROJECT_DIR, or point at the" >&2
  echo "  right place with: PROJECT_DIR=/path/to/armbot ./install-shortcut.sh" >&2
  exit 1
fi

echo "Using project directory: $PROJECT_DIR"

# Icon lives next to run.sh, matching the Icon= path baked into armbot.desktop.
if [ "$SCRIPT_DIR/robox_icon.png" -ef "$PROJECT_DIR/robox_icon.png" ] 2>/dev/null; then
  echo "Icon already at $PROJECT_DIR/robox_icon.png, skipping copy."
else
  echo "Copying icon to $PROJECT_DIR/robox_icon.png..."
  cp "$SCRIPT_DIR/robox_icon.png" "$PROJECT_DIR/robox_icon.png"
fi

# Desktop shortcut, visible on the desktop. sed fills in the real project
# path in place of the __PROJECT_DIR__ placeholder.
mkdir -p "$DESKTOP_DIR"
echo "Installing shortcut to $DESKTOP_DIR/armbot.desktop..."
sed "s|__PROJECT_DIR__|$PROJECT_DIR|g" "$SCRIPT_DIR/armbot.desktop" > "$DESKTOP_DIR/armbot.desktop"
chmod +x "$DESKTOP_DIR/armbot.desktop"

# Also register it in the applications menu, so it's launchable without
# needing the desktop icon specifically.
mkdir -p "$APPS_DIR"
echo "Installing shortcut to $APPS_DIR/armbot.desktop..."
sed "s|__PROJECT_DIR__|$PROJECT_DIR|g" "$SCRIPT_DIR/armbot.desktop" > "$APPS_DIR/armbot.desktop"
chmod +x "$APPS_DIR/armbot.desktop"

# GTK-based file managers (the Raspberry Pi OS desktop included) refuse to
# launch a desktop file until it's marked "trusted" — normally a manual
# right-click step. Do it here automatically if gio is available.
if command -v gio >/dev/null 2>&1; then
  gio set "$DESKTOP_DIR/armbot.desktop" metadata::trusted true 2>/dev/null || true
fi

# Refresh the desktop icon cache so the new entry shows up without a logout.
if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database "$APPS_DIR" 2>/dev/null || true
fi

echo "Done. The Armbot shortcut should now appear on your Desktop and in the applications menu."
