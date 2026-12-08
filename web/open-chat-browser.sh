#!/bin/sh
set -eu
. "$HOME/.config/jetson-voice/jetson-clash.env"

# The desktop may start Chrome before Clash finishes opening its local port.
port=${https_proxy##*:}
until /usr/bin/nc -z -w 1 127.0.0.1 "$port"; do
    sleep 1
done
profile="$HOME/.local/share/jarvis-web/chrome-profile"
set --
if [ "${JARVIS_WEB_UNATTENDED:-0}" = 1 ]; then
    profile=$(/usr/bin/python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))["user_data_dir"])' \
        "$HOME/.config/jetson-voice/web-bridge.json")
    case "$profile" in
        "$HOME/.local/share/jarvis-web/chrome-unattended") ;;
        *) echo 'Unattended mode requires the separate chrome-unattended profile.' >&2; exit 1 ;;
    esac
    umask 077
    mkdir -p "$profile"
    set -- --password-store=basic
fi
exec /usr/bin/google-chrome-stable \
    "$@" \
    "--proxy-server=$https_proxy" \
    --remote-debugging-address=127.0.0.1 --remote-debugging-port=19222 \
    "--user-data-dir=$profile" \
    --no-first-run --no-default-browser-check --new-window https://chatgpt.com/
