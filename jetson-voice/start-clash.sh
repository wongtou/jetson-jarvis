#!/bin/sh
set -eu

# On a cold Jetson, rtc0 can reset the clock after timesyncd restored it.
# The proxy core needs a plausible date even to validate its configuration.
floor=$(stat -c %Y /usr/bin/verge-mihomo)
saved=/var/lib/systemd/timesync/clock
if [ -r "$saved" ]; then
    last_sync=$(stat -c %Y "$saved")
    if [ "$last_sync" -gt "$floor" ]; then floor=$last_sync; fi
fi
if [ "$(date +%s)" -lt "$floor" ]; then
    echo "Waiting for the system clock before starting Clash Verge"
    while [ ! -e /run/systemd/timesync/synchronized ] && [ "$(date +%s)" -lt "$floor" ]; do
        sleep 1
    done
fi
exec /usr/bin/clash-verge "$@"
