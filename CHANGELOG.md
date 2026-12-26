# Changelog

All notable changes to **Linux Wallpaper Engine GUI** are documented in this file.

## [0.3.0] — Unreleased

### Added
- **Wallpaper-specific properties in the right inspector:** Reads `general.properties` (and `general.localization`) from each wallpaper's `project.json` and renders native GTK4 controls (`slider`, `bool`, `combo`, `color`, `text`), persisted per wallpaper and passed to `linux-wallpaperengine` via `--set-property`.
- **AUR packaging:** Added `packaging/aur/PKGBUILD` for `linux-wallpaperengine-gui-git`.
- **Community & release docs:** Added `CHANGELOG.md`, `CONTRIBUTING.md`, `AGENTS.md`, and GitHub issue templates.

## [0.2.0] — 2026-12-25

### Added
- **Multi-monitor switcher & isolated processes:** Run independent wallpapers per display (`DP-2`, `DP-3`, etc.) without interrupting other displays.
- **Centered audio source selector (`Off | DP-2 | DP-3`):** Choose exactly which display outputs sound so multiple monitors never play overlapping audio.
- **Zero-restart live audio & settings:** Live volume/mute/audio-routing over PipeWire/PulseAudio (`pactl` with `LC_ALL=C` and native PipeWire SDL2 client resolution), plus optional per-PID Unix datagram control socket for live `fps`, `scaling`, `pause_on_fullscreen`, and `automute`.
- **Right-side inspector sidebar (`Adw.OverlaySplitView`):** Auto-saved per-wallpaper playback settings, tags, preview, and one-click reset.
- **Autostart & headless `--restore`:** XDG autostart management in `~/.config/autostart/` restoring active multi-monitor setups on desktop login without opening a GUI window.
- **Built-in Setup Assistant & Flatpak packaging:** Live environment check, custom binary picker, extra Workshop folders, build guide, Flatpak manifest, and AppStream metainfo.
- **UI/UX overhaul:** Compact `172×97` gallery cards, inline header search, segmented controls, flat graphite app icon, and `Gtk.FlowBox.set_filter_func()` for zero-rebuild instant search.

### Fixed
- `GObject.BindingFlags` import on GTK4/PyGObject.
- `cosmic-randr list` ANSI escape sequence stripping and disabled output filtering.
- Linux 15-character `/proc/<pid>/comm` truncation when stopping/detecting `linux-wallpaperengine`.
- `Adw.Toast` Pango markup escaping for wallpaper titles containing `&`.
- Clean `ThreadPoolExecutor` shutdown on window close.
- Secondary Steam library discovery via `libraryfolders.vdf`.

## [0.1.0] — 2026-12-25

### Added
- Initial GTK4 / Libadwaita preview gallery for Steam Workshop (`431960`) wallpapers.
- Instant search (`Ctrl+F`), type filters (`Scene`, `Video`, `Web`), and one-click apply/stop.
- Per-user `install.sh` / `uninstall.sh` scripts.
