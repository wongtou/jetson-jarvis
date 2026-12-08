#!/bin/sh
set -eu
. "$HOME/.config/jetson-voice/jetson-clash.env"

# The desktop may start Chrome before Clash finishes opening its local port.
port=${https_proxy##*:}
until /usr/bin/nc -z -w 1 127.0.0.1 "$port"; do
    sleep 1
done
exec /usr/bin/google-chrome-stable \
    "--proxy-server=$https_proxy" \
    --remote-debugging-address=127.0.0.1 --remote-debugging-port=19222 \
    "--user-data-dir=$HOME/.local/share/jarvis-web/chrome-profile" \
    --no-first-run --no-default-browser-check --new-window https://chatgpt.com/
