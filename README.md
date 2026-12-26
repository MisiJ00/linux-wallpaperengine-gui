# Linux Wallpaper Engine GUI

A native **GTK4 / Libadwaita** desktop manager for [`Almamu/linux-wallpaperengine`](https://github.com/Almamu/linux-wallpaperengine) on Linux (Wayland & X11).

<p align="center">
  <img src="data/screenshots/library.png" alt="Wallpaper library with multi-monitor overview bar and per-wallpaper settings inspector" width="100%">
</p>
<p align="center">
  <img src="data/screenshots/workshop.png" alt="In-app Steam Workshop browser with category filters and instant preview" width="100%">
</p>

> **Transparent scope:** This project is a **graphical frontend and process manager** built around [`Almamu/linux-wallpaperengine`](https://github.com/Almamu/linux-wallpaperengine). It does not replace the C++ rendering engine or download paid Steam Workshop content on its own — it discovers your locally subscribed Steam Workshop wallpapers (App ID `431960`) and gives you a fast, native desktop interface to browse, configure, and run them across multiple displays.

---

## Why This GUI?

- **Native GTK4 / Libadwaita (No Electron):** Instant startup, minimal RAM footprint, and native integration with your system dark/light theme and accent color (COSMIC, GNOME, Fedora, and more).
- **True Multi-Monitor Isolation:** Runs one dedicated `linux-wallpaperengine` process per active display so each monitor keeps its own wallpaper and playback settings — changing or stopping Display B never interrupts Display A.
- **No Multi-Monitor Audio Chaos:** A centered **Audio Source Switcher** (`Off | DP-2 | DP-3`) directly under the display selector ensures only one chosen display plays sound at a time.
- **Zero-Restart Live Audio:** Volume, mute, and switching audio between displays are controlled live via PipeWire/PulseAudio (`pactl`) without restarting the wallpaper or resetting playback from `0:00`.
- **Seamless Wallpaper Switching:** When switching wallpapers, the previous wallpaper stays visible during a short overlap handoff until the new instance is initialized — avoiding black flashes.
- **Wallpaper Engine–Style Right Inspector:** Compact `172×97` 16:9 gallery with instant `Gtk.FlowBox` filtering (no thumbnail reloads while typing) paired with a pinned right-side inspector that auto-saves settings per wallpaper (volume, FPS, scaling, fullscreen pause, automute).
- **Headless Autostart & Built-in Setup Assistant:** Restores your last multi-monitor setup on login via `linux-wallpaperengine-gui --restore` without opening a GUI window, and includes an in-app Setup Assistant for custom binary paths and extra Steam Workshop folders.

---

## Compatibility

### Desktop Environments & Display Detection

| Environment / Protocol | Detection Method | Status |
| --- | --- | --- |
| **COSMIC (Wayland)** | `cosmic-randr list` (ANSI-safe, skips disabled outputs) | Tested & supported |
| **wlroots Wayland** (Hyprland, Sway, Niri, River) | `wlr-randr` | Supported |
| **X11** (GNOME X11, i3, XFCE, KDE X11, etc.) | `xrandr --query` | Supported |
| **Flatpak Sandboxes** (Wayland & X11) | `Gdk.Display.get_monitors()` (GDK4 monitor fallback with connector & geometry) | Supported |
| **Fallback (Any Linux)** | `/sys/class/drm/card*-*/status` | Supported |

### Backend (`Almamu/linux-wallpaperengine`)

| Backend Setup | Supported Features | Notes |
| --- | --- | --- |
| **Standard Upstream Build** | **All core features work out of the box** (gallery, search, multi-monitor, audio source switcher, live PipeWire volume/mute, per-wallpaper settings, autostart, setup assistant) | Changing startup-only CLI flags (`FPS`, `Scaling`, `Pause on fullscreen`, `Automute`) falls back gracefully to a seamless overlap restart on that display. |
| **Patched Build with Control Socket** *(optional)* | All features above **+ zero-restart live updates** for `FPS`, `Scaling`, `Pause on fullscreen`, and `Automute` | Uses a per-PID Unix datagram socket (`$XDG_RUNTIME_DIR/linux-wallpaperengine-<pid>.sock`) when present; falls back automatically if absent. |

### Audio & Steam Workshop

| Component | Supported Configurations |
| --- | --- |
| **Audio** | PipeWire (`pipewire-pulse` + `pactl`, including native PipeWire SDL2 streams) and PulseAudio. Works without `pactl` as well (falls back to `--silent`/`--volume` flags). |
| **Steam** | Native Steam (`~/.local/share/Steam`, `~/.steam/steam`), Flatpak Steam (`~/.var/app/com.valvesoftware.Steam/...`), secondary Steam libraries parsed automatically from `libraryfolders.vdf`, plus custom folders via Setup Assistant. |
| **Wallpaper Types** | `Scene`, `Video`, `Web`, `Application` (rendering depends on `linux-wallpaperengine`). |

---

## Requirements

- **Python 3.10+**
- **GTK4 & Libadwaita Python bindings** (`python3-gobject`, `gtk4`, `libadwaita` — preinstalled on Fedora Workstation & COSMIC)
- **[`linux-wallpaperengine`](https://github.com/Almamu/linux-wallpaperengine)** installed in `PATH` (or selected via the built-in Setup Assistant)
- **Steam Workshop items** for Wallpaper Engine (`App ID 431960`)
- *(Optional, recommended)* **`pactl`** (`pulseaudio-utils` / `pipewire-utils`) for zero-restart live audio & per-display audio routing

---

## Installation

### Fedora (COPR)

```bash
sudo dnf copr enable misij00/linux-wallpaperengine-gui && sudo dnf install linux-wallpaperengine-gui
```

### Flatpak Bundle (GitHub Releases — includes bundled `linux-wallpaperengine`)

Download `io.github.misij00.linux-wallpaperengine-gui.flatpak` from the [GitHub Releases](https://github.com/MisiJ00/linux-wallpaperengine-gui/releases) page (the bundle includes a prebuilt `linux-wallpaperengine` engine, so no separate C++ build is needed), then install:

```bash
flatpak install --user ./io.github.misij00.linux-wallpaperengine-gui.flatpak
```

### Arch Linux (AUR)

Build and install from the included AUR package definition ([packaging/aur/PKGBUILD](packaging/aur/PKGBUILD), `linux-wallpaperengine-gui-git`):

```bash
cd packaging/aur
makepkg -si
```

### Run directly from the repository

```bash
PYTHONPATH=src /usr/bin/python3 -m we_gui.main
```

### Install for your user (adds App Overview entry)

```bash
chmod +x install.sh uninstall.sh
./install.sh
```

Launch **Wallpaper Engine GUI** from your application menu or run:

```bash
linux-wallpaperengine-gui
```

Restore your last active multi-monitor state headlessly (also used by the XDG autostart toggle):

```bash
linux-wallpaperengine-gui --restore
```

Uninstall later:

```bash
./uninstall.sh
```

### Packaging & Publishing Files

- **Publishing checklist:** [packaging/PUBLISHING.md](packaging/PUBLISHING.md)
- **Fedora COPR (RPM):** [packaging/rpm/linux-wallpaperengine-gui.spec](packaging/rpm/linux-wallpaperengine-gui.spec)
- **Arch Linux (AUR `PKGBUILD`):** [packaging/aur/PKGBUILD](packaging/aur/PKGBUILD) (`linux-wallpaperengine-gui-git`)
- **Flatpak Manifest & AppStream Metadata:**
  - [packaging/flatpak/io.github.misij00.linux-wallpaperengine-gui.yml](packaging/flatpak/io.github.misij00.linux-wallpaperengine-gui.yml)
  - [data/io.github.misij00.linux-wallpaperengine-gui.metainfo.xml](data/io.github.misij00.linux-wallpaperengine-gui.metainfo.xml)

---

### CLI & D-Bus Remote Control

Commands talk to the running GUI over session D-Bus (`io.github.misij00.linux-wallpaperengine-gui`) and fall back cleanly to headless mode when the GUI is closed:

| Command | Action |
| --- | --- |
| `linux-wallpaperengine-gui --status [--json]` | Show playback state (text or JSON) |
| `linux-wallpaperengine-gui --pause` / `--resume` / `--toggle-pause` | Pause or resume wallpapers |
| `linux-wallpaperengine-gui --mute` / `--unmute` / `--toggle-mute` | Mute or unmute audio |
| `linux-wallpaperengine-gui --next [--monitor M]` | Advance active playlist |
| `linux-wallpaperengine-gui --random [--monitor M]` | Apply random wallpaper |
| `linux-wallpaperengine-gui --stop [--monitor M]` | Stop one display or all |
| `linux-wallpaperengine-gui --apply ID [--monitor M]` | Apply wallpaper by ID |
| `linux-wallpaperengine-gui --profile NAME` | Switch to saved multi-monitor profile |
| `linux-wallpaperengine-gui --import FILE` | Import local video, GIF, or image |
| `linux-wallpaperengine-gui --show` / `--quit` | Show or quit the running GUI |

### Project Structure

| Path | Purpose |
| --- | --- |
| `src/we_gui/main.py` | Entry point (`--restore`, CLI dispatch, `--minimized`, `Adw.Application` launcher) |
| `src/we_gui/models.py` | Core data models (`Wallpaper`, `Monitor`, `Profile`, `Playlist`, `WallpaperSettings`, `AppConfig`) |
| `src/we_gui/config.py` | Hardened XDG JSON config persistence (`~/.config/linux-wallpaperengine-gui/config.json`) |
| `src/we_gui/scanner.py` | Steam Workshop, `libraryfolders.vdf`, and local media scanner |
| `src/we_gui/watcher.py` | Live Steam Workshop directory watcher & Steam URI launcher |
| `src/we_gui/workshop.py` | In-app Steam Workshop browser client, HTML parser, metadata enricher & thumbnail cache |
| `src/we_gui/auto_pause.py` | Reason-based `PauseArbiter` + UPower/PowerProfiles/GameMode/app-rule monitor |
| `src/we_gui/profiles.py` | Pure multi-monitor profile/preset CRUD & resolution logic |
| `src/we_gui/importer.py` | Local video, GIF, and static image importer (`ffmpeg`) + safe deletion |
| `src/we_gui/span.py` | Multi-monitor span crop math & cached per-monitor video slicing |
| `src/we_gui/remote.py` | D-Bus remote control service & CLI runner with headless fallback |
| `src/we_gui/playlists.py` | Pure playlist CRUD & timed rotation selection logic |
| `src/we_gui/tray.py` | Pure `Gio.DBus` `StatusNotifierItem` tray icon & DBusMenu |
| `src/we_gui/engine.py` | Display detection (with geometry), per-monitor & span process control, pause/resume, PipeWire `pactl` live audio, and Unix socket live settings |
| `src/we_gui/autostart.py` | XDG autostart `.desktop` management & `restore_last_state()` (incl. span mode) |
| `src/we_gui/ui/` | GTK4/Libadwaita UI (`main_window.py`, `wallpaper_card.py`, `workshop_view.py`, `playlists_dialog.py`, `profiles_dialog.py`, `setup_assistant.py`, `style.css`) |
| `tests/` | 105 unit & edge-case tests across 16 test modules |
| `AGENTS.md` | Architecture notes, technical invariants, and contributor/agent handoff guide |

---

## Roadmap

### Completed (`v0.1.0` – `v0.2.0`)
- [x] **Milestone 1:** Compact preview gallery, instant search (`Ctrl+F`), type filters, apply/stop
- [x] **Milestone 2:** Multi-monitor switcher, isolated per-monitor processes, centered audio source selector
- [x] **Milestone 3:** Right-side inspector with auto-saved per-wallpaper settings & zero-restart live audio/settings control
- [x] **Milestone 4:** XDG autostart management & headless `--restore` last-state restoration
- [x] **Milestone 5:** Built-in Setup Assistant, Flatpak manifest, and AppStream metadata

### Planned & Completed (`v0.3.0` – `v0.4.0`)
- [x] **Wallpaper-specific properties** (`--set-property` from `project.json`) in the right inspector
- [x] **Favorites, sorting, random wallpaper & quick actions** (Apply to all, open folder/Workshop, hover GIF previews, Pause/Resume, advanced engine flags)
- [x] **Playlists & timed rotation** (per-monitor sequential/random rotation, inspector playlist popover)
- [x] **Optional system tray icon** (zero-dependency `Gio.DBus` `StatusNotifierItem` + `--minimized` background mode)
- [x] **Async Workshop scanning, live download watcher & in-app Steam Workshop browser** (`Library | Workshop` switcher, search/ID/URL lookup, category/sort/rating filters, pagination, preview inspector, live `Installed` badges, 1-click subscribe)
- [x] **Power / battery / GameMode / per-app auto-pause** via UPower, PowerProfiles, GameMode, and `/proc` rules
- [x] **Profiles / presets** (save, update, delete & switch multi-monitor setups)
- [x] **Local media importer** (video, GIF, and static images via `ffmpeg`) with safe deletion
- [x] **Multi-monitor span mode** (virtual bounding-box crop math, cached FFmpeg slices, synchronized single-process playback, autostart restore)
- [x] **CLI / D-Bus remote control** for WM keybinds and scripts (with headless fallback)

---

## Development, Changelog & Contributing

Run the full unit test suite:

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

- [CHANGELOG.md](CHANGELOG.md) — Release history
- [CONTRIBUTING.md](CONTRIBUTING.md) — How to contribute
- [AGENTS.md](AGENTS.md) — Architecture invariants & developer/agent handoff guide

## License

MIT — see [LICENSE](LICENSE).
