#!/bin/sh
# On some Jetson carriers the RTC jumps back to the Unix epoch after power loss.
set -eu
floor=$(stat -c %Y "$HOME/.local/bin/mihomo")
while [ "$(date +%s)" -lt "$floor" ]; do sleep 2; done
