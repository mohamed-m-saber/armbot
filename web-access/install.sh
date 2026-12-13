#!/bin/bash
# Browser access to the robot's screen: http://<hostname>.local:6080
#
# Run ON THE ROBOT as the desktop user (not with sudo; it asks for sudo itself
# only to install packages and rename the robot):
#   ./install.sh                 # keep the current hostname
#   ./install.sh armbot-robox    # also rename the robot -> armbot-robox.local
#
# Safe to run again (e.g. after pulling an update). The existing password is
# kept; change it with ./set-password.sh.
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
NEW_HOSTNAME="${1:-}"
WWW="$HOME/.local/share/robox-web/www"
TOKENS="$HOME/.config/robox-web/tokens"
UNIT_DIR="$HOME/.config/systemd/user"
REBOOT_NEEDED=0

if [ "$(id -u)" -eq 0 ]; then
  echo "Error: run this as the desktop user (e.g. armbot), not with sudo." >&2
  exit 1
fi

# The service files point at ~/armbot_docker/web-access.
if [ "$DIR" != "$HOME/armbot_docker/web-access" ]; then
  echo "Error: this folder must be at $HOME/armbot_docker/web-access (it is at $DIR)." >&2
  exit 1
fi

echo "[1/5] Packages (novnc, websockify)..."
missing=()
for p in novnc websockify; do
  dpkg -s "$p" >/dev/null 2>&1 || missing+=("$p")
done
if [ "${#missing[@]}" -gt 0 ]; then
  sudo apt-get update
  sudo apt-get install -y --no-install-recommends "${missing[@]}"
else
  echo "      already installed"
fi
if [ ! -f /usr/share/novnc/vnc.html ]; then
  echo "Error: /usr/share/novnc/vnc.html not found after installing novnc." >&2
  exit 1
fi

echo "[2/5] Hostname..."
if [ -n "$NEW_HOSTNAME" ] && [ "$(hostname)" != "$NEW_HOSTNAME" ]; then
  if ! [[ "$NEW_HOSTNAME" =~ ^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$ ]]; then
    echo "Error: hostname may only use lowercase letters, digits and '-'." >&2
    exit 1
  fi
  sudo raspi-config nonint do_hostname "$NEW_HOSTNAME"
  REBOOT_NEEDED=1
  echo "      renamed to $NEW_HOSTNAME (active after reboot)"
else
  echo "      keeping $(hostname)"
fi

echo "[3/5] Web page files..."
# noVNC (from the package, linked) + our login page as index.html.
rm -rf "$WWW"
mkdir -p "$WWW"
for f in /usr/share/novnc/*; do
  name="$(basename "$f")"
  [ "$name" = "index.html" ] && continue
  ln -s "$f" "$WWW/$name"
done
cp "$DIR/index.html" "$WWW/index.html"
chmod +x "$DIR/run-web-vnc.sh" "$DIR/set-password.sh"

echo "[4/5] Password..."
if [ -s "$TOKENS" ]; then
  echo "      keeping existing password (change it with ./set-password.sh)"
else
  "$DIR/set-password.sh"
fi

echo "[5/5] Services..."
mkdir -p "$UNIT_DIR"
cp "$DIR/robox-web-vnc.service" "$DIR/robox-web.service" "$UNIT_DIR/"
systemctl --user daemon-reload
systemctl --user enable robox-web-vnc.service robox-web.service
systemctl --user restart robox-web-vnc.service robox-web.service

sleep 3
echo
systemctl --user --no-pager --lines=0 status robox-web-vnc.service robox-web.service || true
echo
NAME="${NEW_HOSTNAME:-$(hostname)}"
echo "Done. From any computer on the same network, open:"
echo "    http://$NAME.local:6080"
echo "Password: $(cut -d: -f1 "$TOKENS")"
if [ "$REBOOT_NEEDED" -eq 1 ]; then
  echo
  echo "Reboot for the new name to work:  sudo reboot"
  echo "(Until then use: http://$(hostname -I | awk '{print $1}'):6080)"
  echo
  echo "IMPORTANT: after the reboot, recreate the GUI container once, or the GUI"
  echo "can't open its window (the X login cookie is tied to the hostname, and the"
  echo "container still has the old one):"
  echo "    cd ~/armbot_docker && DISPLAY=:0 ./run.sh"
fi
