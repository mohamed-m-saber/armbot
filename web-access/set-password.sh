#!/bin/bash
# Set the password for the browser page (http://<robot>.local:6080).
#   ./set-password.sh            -> generate a random password and print it
#   ./set-password.sh MyPass123  -> use the given password
# Allowed characters: letters, digits, dot, dash, underscore (4-64 long).
# Takes effect immediately; no restart needed.
set -euo pipefail

CONF_DIR="$HOME/.config/robox-web"
TOKENS="$CONF_DIR/tokens"

if [ $# -ge 1 ]; then
  PASS="$1"
else
  # No look-alike characters (0/o, 1/l), so it's easy to read and type.
  PASS="$(LC_ALL=C tr -dc 'abcdefghjkmnpqrstuvwxyz23456789' </dev/urandom | head -c 8 || true)"
fi

if ! [[ "$PASS" =~ ^[A-Za-z0-9._-]{4,64}$ ]]; then
  echo "Error: use 4-64 letters, digits, '.', '-' or '_' only." >&2
  exit 1
fi

mkdir -p "$CONF_DIR"
chmod 700 "$CONF_DIR"
umask 077
printf '%s: 127.0.0.1:5901\n' "$PASS" > "$TOKENS"

echo "Browser page password set to: $PASS"
