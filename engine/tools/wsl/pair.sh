#!/bin/sh
# Uso (como root en WSL, tras setup-bluetooth.sh):
#   sh pair.sh /mnt/c/Users/<usuario>/AppData/Local/MuseWindows/state [--force]
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
ROOT=$(cd "$HERE/../../.." && pwd)
export PYTHONPATH="$ROOT/vendor/muse-gadget-sdk/linux/src"
export MUSEGADGET_STATE_DIR=/var/lib/musegadget-windows
export PYTHONUNBUFFERED=1
exec python3 "$HERE/pair_wsl.py" "$@"
