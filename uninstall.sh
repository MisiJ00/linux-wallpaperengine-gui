#!/usr/bin/env bash
set -euo pipefail

APP_ID="io.github.misij00.linux-wallpaperengine-gui"

echo "Uninstalling Linux Wallpaper Engine GUI..."

rm -rf "$HOME/.local/share/linux-wallpaperengine-gui"
rm -f "$HOME/.local/bin/linux-wallpaperengine-gui"
rm -f "$HOME/.local/share/applications/linux-wallpaperengine-gui.desktop"
rm -f "$HOME/.local/share/applications/io.github.linux_wallpaperengine_gui.desktop"
rm -f "$HOME/.local/share/applications/$APP_ID.desktop"
rm -f "$HOME/.local/share/icons/hicolor/scalable/apps/linux-wallpaperengine-gui.svg"
rm -f "$HOME/.local/share/icons/hicolor/scalable/apps/$APP_ID.svg"
rm -f "$HOME/.local/share/metainfo/io.github.linux_wallpaperengine_gui.metainfo.xml"
rm -f "$HOME/.local/share/metainfo/$APP_ID.metainfo.xml"

if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$HOME/.local/share/applications" || true
fi

echo "Uninstalled."
