#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_DIR="$HOME/.local/share/linux-wallpaperengine-gui"
BIN_DIR="$HOME/.local/bin"
DESKTOP_DIR="$HOME/.local/share/applications"
ICON_DIR="$HOME/.local/share/icons/hicolor/scalable/apps"

echo "Installing Linux Wallpaper Engine GUI..."

mkdir -p "$APP_DIR" "$BIN_DIR" "$DESKTOP_DIR" "$ICON_DIR"

rm -rf "$APP_DIR/src"
cp -r "$REPO_DIR/src" "$APP_DIR/src"

cat > "$BIN_DIR/linux-wallpaperengine-gui" <<EOF
#!/usr/bin/env bash
export PYTHONPATH="$APP_DIR/src\${PYTHONPATH:+:\$PYTHONPATH}"
exec python3 -m we_gui.main "\$@"
EOF
chmod +x "$BIN_DIR/linux-wallpaperengine-gui"

cp "$REPO_DIR/data/icons/linux-wallpaperengine-gui.svg" "$ICON_DIR/linux-wallpaperengine-gui.svg"
sed "s|^Exec=.*|Exec=$BIN_DIR/linux-wallpaperengine-gui|" \
    "$REPO_DIR/data/linux-wallpaperengine-gui.desktop" > "$DESKTOP_DIR/linux-wallpaperengine-gui.desktop"

if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$DESKTOP_DIR" || true
fi

if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -f -t "$HOME/.local/share/icons/hicolor" 2>/dev/null || true
fi

echo "Done! Launch 'Wallpaper Engine GUI' from your app overview or run: linux-wallpaperengine-gui"
