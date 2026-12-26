# Changelog

All notable changes to **Linux Wallpaper Engine GUI** are documented in this file.

## [0.4.1] — 2026-12-26

### Added
- **GDK4 monitor detection fallback:** Added `Gdk.Display.get_monitors()` fallback so multi-monitor detection and geometry work reliably inside Flatpak sandboxes without host `randr` binaries.
- **Bundled Flatpak engine & Flathub readiness:** Standardized App-ID to `io.github.misij00.linux-wallpaperengine-gui`, updated Flatpak runtime to GNOME 51 with bundled `linux-wallpaperengine`, and added `flatpak-builder-lint` CI checks.
- **Documentation & screenshots:** Embedded `data/screenshots/library.png` and `data/screenshots/workshop.png` in `README.md` and added installation instructions for Fedora COPR, Flatpak bundles, and Arch Linux (AUR).

### Fixed
- **Missing Steam Workshop button icon:** Replaced non-standard `external-link-symbolic` with `web-browser-symbolic` in `main_window.py` and `workshop_view.py` so the button renders cleanly across Adwaita and freedesktop icon themes.
- **Flatpak dependency builds:** Resolved CMake 4 policy compatibility, GCC 15 C23 `freeglut` build, `libplacebo` Python 3.14 compatibility (`v7.360.1`), `mpv` Wayland/VA-API build (`v0.41.0`), and CEF wrapper `_FORTIFY_SOURCE` redefinition under `-Werror`.

## [0.4.0] — 2026-12-26

### Added
- **Software store packaging & CI/Release automation:** Migrated App-ID to Flathub-verifiable `io.github.MisiJ00.WallpaperEngineGui`, bumped version to `0.4.0`, added Fedora COPR RPM spec (`packaging/rpm/linux-wallpaperengine-gui.spec`), updated Flathub-ready Flatpak manifest (`runtime-version: '48'`, network/UPower/GameMode/SNI permissions, no `org.freedesktop.Flatpak` host escape), updated AUR `PKGBUILD`, added GitHub Actions CI & Release workflow (`.github/workflows/ci-and-release.yml`), added Flatpak Background Portal autostart support, added `/app/bin/linux-wallpaperengine` fallback discovery, and wrote `packaging/PUBLISHING.md`.
- **UI/UX craft polish pass:** De-cluttered HeaderBar with a native `Gio.Menu` primary menu (`open-menu-symbolic`), replaced Unicode `★` filter glyph with `starred-symbolic`, split Inspector quick actions into clean multi-display buttons + utility pill bar (fixes narrow-sidebar overflow), integrated `DisplayOverviewBar` seamlessly onto the gallery canvas, refined `12px`/`11px`/`6px` nested radii & neutral hover elevation across `style.css`, bumped gallery cards to `184×104` and overview tiles to `88×50`, and added a native `Adw.ShortcutsDialog` (`Ctrl+?`).
- **Multi-monitor startup overview bar:** Added `DisplayOverviewBar` (`src/we_gui/ui/display_overview.py`) at the top of the Library showing every connected display left-to-right with its live `80×45` thumbnail (`CoverThumbnailPaintable`), resolution, active wallpaper title, audio icon, and collapse toggle.
- **Background-only autostart & atomic session restore:** Added `StartupNotify=false`, `X-GNOME-Autostart-Delay=2`, and `wait_for_displays=True` retry in `--restore`; atomic `fsync` + `os.replace()` config saves; `last_selected_monitor` persistence; `SIGTERM`/`SIGINT`/`SIGHUP` session-save handlers; and automatic last-session restore when reopening the GUI.
- **Reason-based auto-pause engine:** `PauseArbiter` + `AutoPauseMonitor` supporting UPower battery discharging (with sysfs fallback), `PowerProfiles` `power-saver` mode, Feral GameMode (`ClientCount > 0`), and comma-separated per-app `/proc` rules (`.exe`/Proton aware, excludes self/engine/GUI).
- **Multi-monitor profiles / presets:** Save, update, delete, and apply named setups (wallpapers, audio display, active playlists, span mode) via `ProfilesDialog` (`Ctrl+Shift+P`).
- **Local media importer:** Import local video, GIF, and static images (`ffmpeg`) directly into Wallpaper Engine folder layout with safe deletion restricted strictly to the local wallpapers directory.
- **Multi-monitor span mode:** Virtual bounding-box crop math handling negative offsets, vertical stacks, and mixed resolutions; cached per-monitor FFmpeg video slices; synchronized single-process playback (`apply_span()`); and autostart restoration.
- **CLI & D-Bus remote control:** Exported `io.github.linux_wallpaperengine_gui.Remote` on `Adw.Application`'s D-Bus connection with headless CLI fallback (`--status [--json]`, `--pause`, `--resume`, `--toggle-pause`, `--mute`, `--unmute`, `--toggle-mute`, `--next`, `--random`, `--stop`, `--apply`, `--profile`, `--import`, `--show`, `--quit`).
- **Monitor geometry parsing:** `cosmic-randr`, `wlr-randr`, and `xrandr` parsers now extract `(x, y, width, height)`.
- **In-app Steam Workshop browser:** New `Library | Workshop` header switcher (`Ctrl+Shift+W`) with `WorkshopView` (`src/we_gui/ui/workshop_view.py`) and stdlib-only `src/we_gui/workshop.py`: browse/search/paste ID or URL, sort/rating/category filters, pagination, HTTPS disk-cached thumbnails, detail inspector, live `Installed` badges synced with `WorkshopWatcher`, 1-click `Subscribe in Steam`, and direct `Apply to <monitor>`.
- **Comprehensive edge-case test suite:** Added `tests/test_edge_cases.py`, `tests/test_wallpaper_card.py`, and `tests/test_workshop.py` bringing total coverage to 96 tests.

### Fixed
- **Steam Workshop React SSR parsing & `4K` tag:** Updated `src/we_gui/workshop.py` to parse Steam's new `<script id="valve-ssr-data">` JSON payload (`renderContext.queryData`), skip redundant `GetPublishedFileDetails` calls when metadata is already embedded, add a link-ID fallback, pass `days=7`/`days=-1`, and map the `4K` category chip to Steam's official `3840 x 2160` tag.
- **Hover layout flicker on gallery cards:** Replaced direct `Gtk.Picture.set_paintable()` texture swaps with a fixed-size `CoverThumbnailPaintable` (`Gdk.PaintableFlags.SIZE`) that cover-crops via `Graphene.Rect` and only emits `invalidate-contents`, preventing homogeneous `Gtk.FlowBox` relayout oscillation when hovering animated GIF or non-16:9 previews. Also kept GIF frame scaling proportional.
- `WallpaperEngineController.is_paused()` now detects externally `SIGSTOP`-paused processes via `/proc/<pid>/stat` state `T`/`t`, fixing headless `--toggle-pause`.
- Re-applying a wallpaper while auto-paused preserves active auto-pause reasons and clears stale `manual` pause state on `_on_apply_done()`.
- Hardened `config.py` against corrupt JSON, non-dict roots, invalid enum strings, `bool`/`None`/non-numeric values, and duplicate `pause_apps`.

## [0.3.0] — Unreleased

### Added
- **Favorites, sorting, random & quick actions:** Favorite filter (`★`) & card badges, `A–Z` / `Z–A` / `Newest` / `Favorites` sorting (`FlowBox.set_sort_func`), random wallpaper button (`Ctrl+Shift+R`), `Apply to all`, open folder & Steam Workshop links, and hover-only animated GIF previews.
- **Pause/Resume & advanced engine flags:** Safe `SIGSTOP`/`SIGCONT` pause/resume (`Ctrl+P`) with `SIGCONT` before `SIGTERM` on stop; collapsed inspector expander for `--clamp`, `--disable-mouse`, `--disable-parallax`, `--disable-particles`, and `--no-audio-processing`.
- **Keyboard shortcuts:** `Ctrl+F` (search), `Ctrl+R` (rescan), `Ctrl+M` (mute), `Ctrl+P` (pause/resume), `Ctrl+Shift+R` (random), `Ctrl+L` (playlists), `Ctrl+Q` (quit).
- **Async Workshop scanning & live download watcher:** Non-blocking background scanning, `Gio.FileMonitor` debounced auto-refresh on Workshop downloads, and `Browse Steam Workshop` launcher.
- **Playlists & timed rotation:** Named playlists with sequential/random order, per-monitor rotation timers (pauses silently when wallpapers are paused), `PlaylistsDialog`, `Next` button, and inspector playlist popover.
- **System tray & background mode:** Zero-dependency `Gio.DBus` `StatusNotifierItem` + `com.canonical.dbusmenu` tray icon, `Keep running in tray` toggle, and `--minimized` startup flag.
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
