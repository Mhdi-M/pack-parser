#!/usr/bin/env bash
# Build the one-file Linux desktop app.
#
# Requirements: Python 3.10+, a C toolchain compatible with PyInstaller, and
# the Qt/X11 runtime libraries.  On Debian/Ubuntu:
#
#   sudo apt install python3 python3-venv python3-pip build-essential \
#       libgl1 libegl1 libxkbcommon-x11-0 libxcb-cursor0
#
# Usage:
#   ./build-linux.sh            # build dist/Pack Parser
#   ./build-linux.sh --test     # run the portable smoke check first
set -euo pipefail

cd "$(dirname "$0")"

PYTHON="${PYTHON:-python3}"

if ! command -v "$PYTHON" >/dev/null 2>&1; then
    echo "error: $PYTHON was not found; install Python 3.10+ first" >&2
    exit 1
fi

if [ "${1:-}" = "--test" ]; then
    "$PYTHON" -m pytest -q
    "$PYTHON" tools/smoke.py
fi

"$PYTHON" -m pip install -e ".[ui,mf4,dev]"
"$PYTHON" -m PyInstaller --noconfirm --clean pack-parser-linux.spec

BINARY="dist/Pack Parser"
if [ ! -x "$BINARY" ]; then
    echo "error: expected $BINARY after the build" >&2
    exit 1
fi

echo
echo "Built: $(pwd)/$BINARY"
echo "Run it directly, or install a menu entry with:"
echo "  ./install-linux.sh"
echo
echo "Optional frozen selftest (needs your own recording):"
echo "  \"$BINARY\" --selftest /path/to/recording.pack /path/to/recording.MF4"
