#!/bin/sh
# Second VNC server, used only by the browser page (noVNC).
#
# The main VNC server on port 5900 only offers login methods a browser can't
# do (RSA-AES and VeNCrypt X509Plain), so the browser page talks to this
# extra instance instead. It listens on 127.0.0.1 only — it is NOT reachable
# from the network — and has no VNC password of its own: the password check
# happens in front of it, in websockify (see robox-web.service / tokens file).
set -eu

CONFIG="$1"

# Same keyboard layout as the desktop, like the system wayvnc and Raspberry
# Pi Connect do, so typed characters come out right.
if [ -r /etc/default/keyboard ]; then
  . /etc/default/keyboard
fi
export XKB_DEFAULT_MODEL="${XKBMODEL:-pc105}"
export XKB_DEFAULT_LAYOUT="${XKBLAYOUT:-us}"
export XKB_DEFAULT_VARIANT="${XKBVARIANT:-}"

# --disable-resizing: a browser window must never change the robot's screen size.
exec /usr/bin/wayvnc \
  --config "$CONFIG" \
  --render-cursor \
  --disable-resizing \
  --socket="${XDG_RUNTIME_DIR}/robox-web-wayvnc-ctl.sock" \
  127.0.0.1 5901
