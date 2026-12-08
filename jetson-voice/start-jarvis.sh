#!/bin/sh
set -eu
umask 077
. "$HOME/.config/jetson-voice/env"
cd "$HOME/jetson-voice"
exec .venv/bin/python -u jarvis_startup.py "$@"

