#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_ID="io.github.misij00.linux-wallpaperengine-gui"
APP_DIR="$HOME/.local/share/linux-wallpaperengine-gui"
BIN_DIR="$HOME/.local/bin"
DESKTOP_DIR="$HOME/.local/share/applications"
ICON_DIR="$HOME/.local/share/icons/hicolor/scalable/apps"
METAINFO_DIR="$HOME/.local/share/metainfo"

echo "Installing Linux Wallpaper Engine GUI ($APP_ID)..."

mkdir -p "$APP_DIR" "$BIN_DIR" "$DESKTOP_DIR" "$ICON_DIR" "$METAINFO_DIR"

rm -rf "$APP_DIR/src"
cp -r "$REPO_DIR/src" "$APP_DIR/src"
find "$APP_DIR/src" -type d -name "__pycache__" -exec rm -rf {} +

cat > "$BIN_DIR/linux-wallpaperengine-gui" <<EOF
#!/usr/bin/env bash
export PYTHONPATH="$APP_DIR/src\${PYTHONPATH:+:\$PYTHONPATH}"
exec /usr/bin/python3 -m we_gui.main "\$@"
EOF
chmod +x "$BIN_DIR/linux-wallpaperengine-gui"

# Clean up legacy desktop/icon names from pre-0.4.0 installs
rm -f "$DESKTOP_DIR/linux-wallpaperengine-gui.desktop"
rm -f "$DESKTOP_DIR/io.github.linux_wallpaperengine_gui.desktop"
rm -f "$ICON_DIR/linux-wallpaperengine-gui.svg"
rm -f "$METAINFO_DIR/io.github.linux_wallpaperengine_gui.metainfo.xml"

cp "$REPO_DIR/data/icons/$APP_ID.svg" "$ICON_DIR/$APP_ID.svg"
cp "$REPO_DIR/data/$APP_ID.metainfo.xml" "$METAINFO_DIR/$APP_ID.metainfo.xml"
sed "s|^Exec=.*|Exec=$BIN_DIR/linux-wallpaperengine-gui|" \
    "$REPO_DIR/data/$APP_ID.desktop" > "$DESKTOP_DIR/$APP_ID.desktop"

if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$DESKTOP_DIR" || true
fi

if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -f -t "$HOME/.local/share/icons/hicolor" 2>/dev/null || true
fi

echo "Done! Launch 'Wallpaper Engine GUI' from your app overview or run: linux-wallpaperengine-gui"
