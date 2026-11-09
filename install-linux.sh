#!/usr/bin/env bash
# Install the Linux desktop app for the current user.
#
# Build first with ./build-linux.sh, then run:
#   ./install-linux.sh
#
# The binary goes to ~/.local/bin/pack-parser and the menu entry to
# ~/.local/share/applications.  Set PREFIX to install somewhere else, for
# example:  PREFIX=/usr/local sudo -E ./install-linux.sh
set -euo pipefail

cd "$(dirname "$0")"

PREFIX="${PREFIX:-$HOME/.local}"
BINARY="dist/Pack Parser"
ICON_SOURCE="packparser/resources/pack-parser.png"
ICON_DIR="$PREFIX/share/icons/hicolor/256x256/apps"
APP_DIR="$PREFIX/share/applications"

if [ ! -x "$BINARY" ]; then
    echo "error: $BINARY was not found; run ./build-linux.sh first" >&2
    exit 1
fi
if [ ! -f "$ICON_SOURCE" ]; then
    echo "error: $ICON_SOURCE is missing" >&2
    exit 1
fi

install -d "$PREFIX/bin" "$ICON_DIR" "$APP_DIR"
install -m 755 "$BINARY" "$PREFIX/bin/pack-parser"
install -m 644 "$ICON_SOURCE" "$ICON_DIR/pack-parser.png"

sed \
    -e "s|@EXEC@|$PREFIX/bin/pack-parser|g" \
    -e "s|@ICON@|$ICON_DIR/pack-parser.png|g" \
    pack-parser.desktop.in > "$APP_DIR/pack-parser.desktop"
chmod 644 "$APP_DIR/pack-parser.desktop"

update-desktop-database "$APP_DIR" >/dev/null 2>&1 || true
gtk-update-icon-cache "$PREFIX/share/icons/hicolor" >/dev/null 2>&1 || true

echo "Installed:"
echo "  $PREFIX/bin/pack-parser"
echo "  $APP_DIR/pack-parser.desktop"
echo
echo "Launch “Pack Parser” from the application menu, or run:"
echo "  $PREFIX/bin/pack-parser"
