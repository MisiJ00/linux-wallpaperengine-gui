# AGENTS.md — Developer & Agent Handoff Guide

This document captures the architecture, hard-won technical invariants, UI design direction, verification commands, and next roadmap steps so any future agent or contributor can pick up work on `linux-wallpaperengine-gui` without regressions.

---

## 1. Project Overview

- **App:** `linux-wallpaperengine-gui` (`v0.4.1`, `APP_ID = "io.github.misij00.linux-wallpaperengine-gui"`)
- **Stack:** Python 3.10+, GTK4, Libadwaita (`Adw`), PipeWire/PulseAudio (`pactl`), XDG Autostart, Flatpak
- **Backend:** Wraps [`Almamu/linux-wallpaperengine`](https://github.com/Almamu/linux-wallpaperengine) (local patched C++ build at `/home/mustafa/linux-wallpaperengine`, also fully compatible with unpatched upstream builds).

---

## 2. Git Workflow Rules (Mandatory)

- **Never push (`git push` is forbidden):** The user always reviews and pushes commits manually.
- **Commit after every meaningful change:** After completing any non-trivial feature, fix, or refactor (once tests and checks pass), create a clean, descriptive local `git commit` automatically.

---

## 3. Repository Map

| Path | Responsibility |
| --- | --- |
| `src/we_gui/main.py` | Entry point: handles headless `--restore` *before* importing GTK, otherwise launches `Adw.Application` + CSS + clean shutdown. |
| `src/we_gui/models.py` | Core dataclasses (`Wallpaper`, `Monitor`, `WallpaperSettings`, `AppConfig` with `audio_monitor` and per-wallpaper `wallpaper_settings`). |
| `src/we_gui/config.py` | Hardened XDG JSON persistence (`~/.config/linux-wallpaperengine-gui/config.json`). |
| `src/we_gui/scanner.py` | Scans Steam Workshop (`431960`) across native Steam, Flatpak Steam, `libraryfolders.vdf`, local imported media, and `custom_workshop_dirs`. |
| `src/we_gui/watcher.py` | `WorkshopWatcher` (`Gio.FileMonitor`, debounced auto-rescan) and `open_steam_workshop()`. |
| `src/we_gui/workshop.py` | Stdlib-only Steam Workshop browse client, HTML parser, `GetPublishedFileDetails` enricher, and HTTPS disk-cached thumbnail loader. |
| `src/we_gui/auto_pause.py` | Reason-based `PauseArbiter`, sysfs battery fallback, safe `/proc` app matcher, and `AutoPauseMonitor` (UPower, PowerProfiles, GameMode). |
| `src/we_gui/profiles.py` | Pure multi-monitor profile/preset CRUD and resolution helpers. |
| `src/we_gui/importer.py` | Local video, GIF, and static image importer (`ffmpeg`) with strict path-safe deletion. |
| `src/we_gui/span.py` | Multi-monitor span crop geometry math and cached per-monitor FFmpeg video slicing. |
| `src/we_gui/remote.py` | Session D-Bus remote control service (`io.github.misij00.linux_wallpaperengine_gui.Remote`) and CLI runner with headless fallback. |
| `src/we_gui/playlists.py` | Pure playlist CRUD and sequential/random rotation selection helpers. |
| `src/we_gui/tray.py` | Zero-dependency `Gio.DBus` `StatusNotifierItem` + `com.canonical.dbusmenu` tray icon. |
| `src/we_gui/engine.py` | Engine binary discovery, display detection with geometry (`cosmic-randr`, `wlr-randr`, `xrandr`, DRM), per-monitor & span process management, pause/resume (`SIGSTOP`/`SIGCONT` + `/proc/<pid>/stat` detection), seamless overlap swap, live PipeWire audio routing (`pactl`), and live Unix socket control. |
| `src/we_gui/autostart.py` | XDG autostart `.desktop` entry (`~/.config/autostart/linux-wallpaperengine-gui-restore.desktop`) and `restore_last_state()` (including span mode). |
| `src/we_gui/ui/main_window.py` | Main `Adw.ApplicationWindow`: inline header search, centered monitor switcher, sub-toolbar type filters + sort + centered audio source selector, `Gtk.FlowBox` gallery, and right-side `Adw.OverlaySplitView` inspector. |
| `src/we_gui/ui/display_overview.py` | Collapsible multi-monitor startup overview bar (`DisplayOverviewBar`, `DisplayTile` with `CoverThumbnailPaintable`). |
| `src/we_gui/ui/wallpaper_card.py` | Compact `172×97` 16:9 card widget with fixed-size `CoverThumbnailPaintable` (prevents FlowBox hover relayouts), async `ThreadPoolExecutor` thumbnail loading, favorite badge, hover-only GIF animation, and clean `shutdown_thumbnail_loader()`. |
| `src/we_gui/ui/workshop_view.py` | In-app Steam Workshop browser view (`WorkshopCard`, category/sort/rating filters, pagination, detail inspector, live `Installed` sync, `shutdown_workshop_loader()`). |
| `src/we_gui/ui/playlists_dialog.py` | Modal `PlaylistsDialog` for creating, editing, and starting/stopping rotating playlists per monitor. |
| `src/we_gui/ui/profiles_dialog.py` | Modal `ProfilesDialog` for saving, updating, deleting, and applying multi-monitor setups. |
| `src/we_gui/ui/setup_assistant.py` | Built-in `SetupAssistantDialog` for live environment checks, custom binary path, extra Workshop folders, and build instructions. |
| `src/we_gui/ui/style.css` | GTK4/Libadwaita stylesheet (zero CSS parser warnings). |
| `data/` | `.desktop` entry, flat graphite SVG icon, and AppStream `metainfo.xml`. |
| `packaging/flatpak/` | Flathub-ready Flatpak manifest (`io.github.misij00.linux-wallpaperengine-gui.yml`). |
| `packaging/rpm/` | Fedora COPR RPM spec (`linux-wallpaperengine-gui.spec`). |
| `packaging/PUBLISHING.md` | Store publishing guide (GitHub Releases, Fedora COPR, Flathub, AUR). |
| `.github/workflows/` | Automated Fedora CI, RPM build, Flatpak build, and tag release workflow. |
| `install.sh` / `uninstall.sh` | Per-user installer into `~/.local/{share,bin}` using `/usr/bin/python3` and Wayland-matching `io.github.misij00.linux-wallpaperengine-gui.desktop`. |
| `tests/` | 105 unit & edge-case tests (`test_scanner.py`, `test_watcher.py`, `test_workshop.py`, `test_wallpaper_card.py`, `test_session_and_overview.py`, `test_auto_pause.py`, `test_profiles.py`, `test_importer.py`, `test_span.py`, `test_remote.py`, `test_playlists.py`, `test_tray.py`, `test_engine.py`, `test_config.py`, `test_autostart.py`, `test_edge_cases.py`). |

---

## 4. Critical Technical Invariants (Do Not Break)

1. **One `linux-wallpaperengine` process per active display:**
   - `--silent` and `--volume` are process-level in `linux-wallpaperengine`. Running one process per monitor isolates audio so only `config.audio_monitor` plays sound, allows independent per-monitor settings, and prevents changes on Display B from interrupting Display A.
2. **15-character `/proc/<pid>/comm` limit on Linux:**
   - `"linux-wallpaperengine"` is 21 chars and gets truncated to `"linux-wallpaper"`. Never use `pkill -x` / `pgrep -x`. Always use `ENGINE_PROC_PATTERN = r"(^|/)linux-wallpaperengine(\s|$)"` with `-f` (matches the engine, excludes `linux-wallpaperengine-gui`).
   - Match monitor PIDs using regex boundary `--screen-root\s+(\S+)` (avoid `DP-1` matching `DP-10`).
3. **Native PipeWire SDL2 live audio (`pactl`):**
   - Always pass `LC_ALL=C` to `pactl` (non-English locales output `Ziel-Eingabe #` instead of `Sink Input #`).
   - SDL2's native PipeWire backend omits `application.process.id` and `application.process.binary` on `sink-inputs`; always resolve PIDs by cross-referencing `pactl list clients` (`Client #<serial>` / `object.id`) with `pactl list sink-inputs` (`Client:` / `client.id`).
   - When `pactl` is available, launch displays with `--volume 100` (since `--silent` skips `SDL_OpenAudioDevice()` completely) and immediately apply mute/volume via `pactl`.
   - Always set volume *before* unmuting (avoids full-volume spikes) and set *both* `mute=1` and `volume=0%` when muting (avoids false `PulseAudioPlayingDetector` automutes).
4. **Live runtime settings socket (optional C++ enhancement):**
   - `send_live_settings()` sends newline-separated `key=value` datagrams (`fps`, `scaling`, `pause_on_fullscreen`, `automute`) to `$XDG_RUNTIME_DIR/linux-wallpaperengine-<pid>.sock` (fallback `/tmp/linux-wallpaperengine-<pid>.sock`).
   - This is supported by the user's local patched C++ build in `/home/mustafa/linux-wallpaperengine` (rebuilt via `cmake --build /home/mustafa/linux-wallpaperengine/build --parallel`).
   - If no socket exists (unpatched upstream `linux-wallpaperengine`), `send_live_settings()` returns `False` and the GUI gracefully falls back to a seamless overlap restart (`apply_monitor()`).
5. **Monitor detection (`cosmic-randr`):**
   - `cosmic-randr list` emits ANSI escape sequences (`\x1b[1mDP-2\x1b[0m`) and includes `(disabled)` outputs. Always strip ANSI codes and skip disabled monitors.
6. **GTK4 / Libadwaita rules:**
   - Use `GObject.BindingFlags` (not `Gio.BindingFlags`).
   - Set `toast.set_use_markup(False)` on `Adw.Toast` (wallpaper titles often contain `&`).
   - Create `Gdk.Texture.new_for_pixbuf()` on the GTK main thread, never in worker threads.
   - Use `Gtk.FlowBox.set_filter_func()` + `invalidate_filter()` for search/filter (never destroy & rebuild cards on keypress).
   - Call `shutdown_thumbnail_loader()` on `close-request` and `do_shutdown` so non-daemon `ThreadPoolExecutor` threads never block process exit.
   - GTK4 CSS does not support `overflow: hidden` (use `widget.set_overflow(Gtk.Overflow.HIDDEN)` in Python).

---

## 5. UI / UX Design Direction

Follow **Operate-mode studio craft** (quiet, precise, Libadwaita-native):
- **Neutral chrome:** Let the wallpapers be the only saturated color stage. No colored glows, no neon category badges, no glossy icon gradients.
- **Spacing & radii:** Strict 4px grid; nested radii (`10px` cards / `9px` preview / `4px` tags; `8px` segmented controls / `6px` inner buttons).
- **Signature detail:** A 6px `@accent_bg_color` live-status dot (`.live-dot`) marks active cards and active displays.
- **Typography:** Sentence case, weights `400`/`500`, `font-feature-settings: "tnum" 1` for counts/IDs/FPS/percentages, visible `:focus-visible` outlines.
- **Layout:** Compact inline search + centered display switcher in `Adw.HeaderBar`; sub-toolbar with type filters (left), centered audio source switcher (`Off | DP-2 | DP-3`) directly below the display switcher, and status/stop controls (right); right-side pinned `Adw.OverlaySplitView` inspector (`284–308px`) with auto-saved per-wallpaper settings.

---

## 6. Verification Commands

Run all unit tests (34 tests):
```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

Validate all `gi.repository` symbols & GTK4 CSS syntax (headless-safe):
```bash
PYTHONPATH=src python3 -c "
import ast, pathlib, gi
gi.require_version('Gtk', '4.0'); gi.require_version('Adw', '1')
gi.require_version('Gdk', '4.0'); gi.require_version('GdkPixbuf', '2.0')
from gi.repository import Adw, Gdk, GdkPixbuf, Gio, GLib, GObject, Gtk, Pango
mods = {'Adw': Adw, 'Gdk': Gdk, 'GdkPixbuf': GdkPixbuf, 'Gio': Gio, 'GLib': GLib, 'GObject': GObject, 'Gtk': Gtk, 'Pango': Pango}
for p in pathlib.Path('src').rglob('*.py'):
    for node in ast.walk(ast.parse(p.read_text())):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in mods:
            assert hasattr(mods[node.value.id], node.attr), f'{p}:{node.lineno}'
provider = Gtk.CssProvider()
errs = []
provider.connect('parsing-error', lambda _p, s, e: errs.append(f'{s.to_string()}: {e.message}'))
provider.load_from_path('src/we_gui/ui/style.css')
assert not errs, errs
print('GI + CSS OK')
"
```

Reinstall user launcher after changes:
```bash
./install.sh
```

---

## 7. Roadmap Status & Next Steps (`v0.3.0+`)

### Completed (`v0.1.0` – `v0.4.0`)
- [x] Milestone 1: Preview gallery, instant search, type filters, apply/stop
- [x] Milestone 2: Multi-monitor switcher + isolated per-monitor processes + centered audio source selector
- [x] Milestone 3: Right-side inspector with auto-saved per-wallpaper settings + zero-restart live audio & live socket control
- [x] Milestone 4: XDG autostart & headless `--restore` last-state restoration
- [x] Milestone 5: Built-in Setup Assistant + Flatpak manifest & AppStream metainfo
- [x] Wallpaper-specific properties (`project.json` -> `--set-property`)
- [x] Favorites, sorting, random wallpaper, quick actions, pause/resume (`SIGSTOP`/`SIGCONT`), advanced engine flags, hover GIF previews, keyboard shortcuts
- [x] Async Workshop scanning, `Gio.FileMonitor` live download watcher, Steam Workshop launcher, and in-app Workshop browser (`WorkshopView`)
- [x] Hover layout flicker fix (`CoverThumbnailPaintable` with `Gdk.PaintableFlags.SIZE`)
- [x] Playlists & timed rotation (`PlaylistsDialog`, per-monitor timers, inspector popover)
- [x] Zero-dependency `Gio.DBus` `StatusNotifierItem` system tray & `--minimized` background mode
- [x] Reason-based auto-pause engine (UPower battery, PowerProfiles, GameMode, `/proc` app rules)
- [x] Multi-monitor profiles / presets (`ProfilesDialog`)
- [x] Local media importer (video, GIF, static images via `ffmpeg`) with safe deletion
- [x] Multi-monitor span mode (crop geometry, cached slicing, synchronized single-process playback, autostart restore)
- [x] CLI & D-Bus remote control (`io.github.misij00.linux_wallpaperengine_gui.Remote`) with headless fallback
- [x] Comprehensive edge-case test suite (89 tests passing)

### Recommended Next Steps for Future Agents
1. **Upstream/packaging polish:** Test Flatpak build with `flatpak-builder` and optionally document or upstream the C++ live-control socket patch from `/home/mustafa/linux-wallpaperengine`.
2. **Real-session smoke verification:** Verify UPower/PowerProfiles, GameMode, tray icon rendering, span video slicing, and live D-Bus control in an active COSMIC/Hyprland/GNOME desktop session.
3. **Optional enhancements:** Per-profile auto-switching rules (e.g. time-of-day schedule), playlist export/import, and optional UI progress bar for long 4K span crops.
