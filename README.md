# Linux Wallpaper Engine GUI

A modern **GTK4 / Libadwaita** desktop manager for [`linux-wallpaperengine`](https://github.com/Almamu/linux-wallpaperengine) on Linux (Wayland & X11 — great on COSMIC, Hyprland, Sway, and more).

## Features (v0.1.0)

- **Preview Gallery:** Responsive card grid displaying Steam Workshop thumbnails (`preview.jpg` / `.png` / `.gif`), titles, and type badges (`Scene`, `Video`, `Web`)
- **Instant Search & Filtering:** Search by title, tag, or Workshop ID (`Ctrl+F`) and filter by wallpaper type
- **Auto-Detection:** Automatically discovers Steam Workshop folders (native Steam & Flatpak) and connected displays (`cosmic-randr`, `wlr-randr`, `xrandr`, DRM)
- **One-Click Apply & Stop:** Apply wallpapers immediately via `linux-wallpaperengine`, toggle mute, or stop the active wallpaper

## Roadmap

- [x] **Milestone 1:** Preview gallery, search, type filters, one-click apply/stop
- [x] **Milestone 2:** Multi-monitor selector (assign different wallpapers per display)
- [x] **Milestone 3:** Per-wallpaper settings (volume, FPS limit, scaling, fullscreen pause, automute)
- [x] **Milestone 4:** Autostart management & last-state restoration
- [ ] **Milestone 5:** Built-in setup assistant for `linux-wallpaperengine` + Flatpak packaging

## Requirements

- Python 3.10+
- GTK4 & Libadwaita Python bindings (`python3-gobject`, `gtk4`, `libadwaita` — preinstalled on Fedora Workstation)
- [`linux-wallpaperengine`](https://github.com/Almamu/linux-wallpaperengine) installed in your `PATH`
- Wallpaper Engine subscribed items in Steam (Workshop App ID `431960`)

## Quick Start

### Run directly from the repository

```bash
PYTHONPATH=src python3 -m we_gui.main
```

### Install for your user (adds App Overview entry)

```bash
chmod +x install.sh uninstall.sh
./install.sh
```

To remove it later:

```bash
./uninstall.sh
```

## Development

Run unit tests:

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

## License

MIT — see [LICENSE](LICENSE).
