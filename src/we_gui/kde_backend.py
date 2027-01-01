"""KDE Plasma 6 Wallpaper Engine plugin backend via org.kde.PlasmaShell D-Bus."""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .models import Monitor, Wallpaper, WallpaperSettings

PLASMA_SHELL_BUS = "org.kde.PlasmaShell"
PLASMA_SHELL_PATH = "/PlasmaShell"
PLASMA_SHELL_IFACE = "org.kde.PlasmaShell"

KNOWN_KDE_PLUGIN_IDS: tuple[str, ...] = (
    "com.github.captsilver.wallpaperEngineKde",
    "com.github.rainypixel.wallpaperEngineKde",
    "com.github.catsout.wallpaperEngineKde",
)

PLUGIN_DBUS_SERVICES: dict[str, str] = {
    "com.github.captsilver.wallpaperEngineKde": "com.github.captsilver.WallpaperEngine",
    "com.github.rainypixel.wallpaperEngineKde": "com.github.rainypixel.WallpaperEngine",
}

DEFAULT_FALLBACK_WALLPAPER_PLUGIN = "org.kde.image"


@dataclass(frozen=True)
class KdePluginInfo:
    """Metadata for an installed KDE Plasma Wallpaper Engine plugin."""

    plugin_id: str
    path: Path
    version: str = ""
    dbus_service: str = ""


def is_kde_plasma_session(env: dict[str, str] | None = None) -> bool:
    """Return True if the current desktop session is KDE Plasma."""
    environ = env if env is not None else os.environ
    desktops = [part.strip().lower() for part in environ.get("XDG_CURRENT_DESKTOP", "").split(":") if part.strip()]
    if "kde" in desktops:
        return True
    if environ.get("KDE_FULL_SESSION", "").strip().lower() in ("true", "1"):
        return True
    session = environ.get("DESKTOP_SESSION", "").strip().lower()
    return "plasma" in session or session == "kde"


def _plugin_search_roots() -> list[Path]:
    xdg_data_home = os.environ.get("XDG_DATA_HOME")
    user_root = (Path(xdg_data_home) if xdg_data_home else Path.home() / ".local" / "share") / "plasma" / "wallpapers"
    return [
        user_root,
        Path("/usr/local/share/plasma/wallpapers"),
        Path("/usr/share/plasma/wallpapers"),
    ]


def _read_plugin_metadata(plugin_dir: Path) -> tuple[str, str]:
    """Return (plugin_id, version) from metadata.json if present."""
    meta_path = plugin_dir / "metadata.json"
    if not meta_path.is_file():
        return (plugin_dir.name, "")
    try:
        data = json.loads(meta_path.read_text(encoding="utf-8"))
        kplugin = data.get("KPlugin", {}) if isinstance(data, dict) else {}
        pid = str(kplugin.get("Id") or plugin_dir.name)
        ver = str(kplugin.get("Version") or "")
        return (pid, ver)
    except Exception:
        return (plugin_dir.name, "")


def find_kde_plugin(search_roots: list[Path] | None = None) -> KdePluginInfo | None:
    """Locate an installed wallpaper-engine-kde-plugin package."""
    roots = search_roots if search_roots is not None else _plugin_search_roots()

    # Check known plugin IDs first in deterministic priority order.
    for root in roots:
        if not root.is_dir():
            continue
        for known_id in KNOWN_KDE_PLUGIN_IDS:
            candidate = root / known_id
            if candidate.is_dir() and (candidate / "contents" / "ui" / "main.qml").is_file():
                pid, version = _read_plugin_metadata(candidate)
                return KdePluginInfo(
                    plugin_id=pid,
                    path=candidate,
                    version=version,
                    dbus_service=PLUGIN_DBUS_SERVICES.get(pid, ""),
                )

    # Fallback: scan for any Plasma wallpaper plugin containing "wallpaperenginekde" in its ID.
    for root in roots:
        if not root.is_dir():
            continue
        try:
            entries = sorted(root.iterdir(), key=lambda p: p.name)
        except OSError:
            continue
        for candidate in entries:
            if not candidate.is_dir():
                continue
            if "wallpaperenginekde" not in candidate.name.lower():
                continue
            if not (candidate / "contents" / "ui" / "main.qml").is_file():
                continue
            pid, version = _read_plugin_metadata(candidate)
            return KdePluginInfo(
                plugin_id=pid,
                path=candidate,
                version=version,
                dbus_service=PLUGIN_DBUS_SERVICES.get(pid, ""),
            )

    return None


def scaling_to_kde_display_mode(scaling: str) -> int:
    """Map WallpaperSettings.scaling to KDE plugin DisplayMode enum (0=Aspect, 1=Crop, 2=Scale)."""
    mapping = {
        "fit": 0,      # Keep Aspect Ratio
        "default": 1,  # Scale and Crop
        "fill": 1,     # Scale and Crop
        "stretch": 2,  # Stretch / Scale
    }
    return mapping.get(scaling, 1)


def settings_to_kde_pause_mode(settings: WallpaperSettings) -> int:
    """Map WallpaperSettings.no_fullscreen_pause to KDE plugin PauseMode (0=Never, 5=FullScreen)."""
    return 0 if settings.no_fullscreen_pause else 5


def infer_steam_library_path(wallpaper_path: Path) -> str:
    """Infer the Steam library root containing steamapps/ from a wallpaper path."""
    for parent in wallpaper_path.parents:
        if parent.name == "steamapps":
            return str(parent.parent)
    candidates = [
        Path.home() / ".local" / "share" / "Steam",
        Path.home() / ".steam" / "steam",
        Path.home() / ".var" / "app" / "com.valvesoftware.Steam" / ".local" / "share" / "Steam",
    ]
    for candidate in candidates:
        if (candidate / "steamapps").is_dir():
            return str(candidate)
    return ""


def format_kde_wallpaper_source(wallpaper: Wallpaper) -> tuple[str, str]:
    """Return (WallpaperSource, WallpaperWorkShopId) for the KDE Plasma plugin.

    Matches Common.packWallpaperSource: `<wallpaper_dir>/<file>+<type>`.
    """
    wp_dir = wallpaper.path
    project_json = wp_dir / "project.json"
    file_name = ""
    wp_type = wallpaper.wallpaper_type if wallpaper.wallpaper_type != "unknown" else "scene"

    if project_json.is_file():
        try:
            data = json.loads(project_json.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                file_name = str(data.get("file") or "").strip()
                raw_type = str(data.get("type") or "").strip().lower()
                if raw_type:
                    wp_type = raw_type
        except Exception:
            pass

    if not file_name:
        if (wp_dir / "scene.pkg").is_file():
            file_name = "scene.pkg"
        elif (wp_dir / "index.html").is_file():
            file_name = "index.html"
            wp_type = "web"
        else:
            for ext in ("*.mp4", "*.webm", "*.mkv", "*.gif"):
                matches = sorted(wp_dir.glob(ext))
                if matches:
                    file_name = matches[0].name
                    wp_type = "video"
                    break

    source = f"{wp_dir / file_name}+{wp_type}" if file_name else f"{wp_dir}+{wp_type}"
    workshop_id = wallpaper.id if wallpaper.id.isdigit() else ""
    return (source, workshop_id)


def _js_str(value: str) -> str:
    return json.dumps(value)


def _build_screen_matcher_js(screen_index: int, monitor: Monitor | None) -> str:
    """Return JS expression matching a Plasma desktop containment `d` to a monitor."""
    if monitor is not None and monitor.width > 0 and monitor.height > 0:
        return (
            f"(function(d) {{"
            f" if (d.screen < 0) return false;"
            f" try {{"
            f"   var g = screenGeometry(d.screen);"
            f"   if (g && g.x === {monitor.x} && g.y === {monitor.y}"
            f"       && g.width === {monitor.width} && g.height === {monitor.height}) return true;"
            f" }} catch (e) {{}}"
            f" return d.screen === {screen_index};"
            f"}})(d)"
        )
    return f"(d.screen === {screen_index})"


def build_apply_script(
    plugin_id: str,
    screen_index: int,
    monitor: Monitor | None,
    wallpaper_source: str,
    workshop_id: str,
    steam_library: str,
    settings: WallpaperSettings,
    *,
    effective_silent: bool,
    effective_volume: int,
) -> str:
    """Build a PlasmaShell evaluateScript snippet to apply a wallpaper on one screen."""
    matcher = _build_screen_matcher_js(screen_index, monitor)
    display_mode = scaling_to_kde_display_mode(settings.scaling)
    pause_mode = settings_to_kde_pause_mode(settings)
    fps = max(1, int(settings.fps))
    vol = max(0, min(100, int(effective_volume)))
    mute_js = "true" if effective_silent else "false"
    mouse_js = "false" if settings.disable_mouse else "true"

    lines = [
        "var allDesktops = desktops();",
        "for (var i = 0; i < allDesktops.length; i++) {",
        "  var d = allDesktops[i];",
        f"  if ({matcher}) {{",
        f"    d.wallpaperPlugin = {_js_str(plugin_id)};",
        f"    d.currentConfigGroup = ['Wallpaper', {_js_str(plugin_id)}, 'General'];",
    ]
    if steam_library:
        lines.append(f"    d.writeConfig('SteamLibraryPath', {_js_str(steam_library)});")
    lines.extend(
        [
            f"    d.writeConfig('WallpaperWorkShopId', {_js_str(workshop_id)});",
            f"    d.writeConfig('WallpaperSource', {_js_str(wallpaper_source)});",
            f"    d.writeConfig('DisplayMode', {display_mode});",
            f"    d.writeConfig('Fps', {fps});",
            f"    d.writeConfig('MuteAudio', {mute_js});",
            f"    d.writeConfig('Volume', {vol});",
            f"    d.writeConfig('PauseMode', {pause_mode});",
            f"    d.writeConfig('MouseInput', {mouse_js});",
            "    d.writeConfig('UserPaused', false);",
            "  }",
            "}",
        ]
    )
    return "\n".join(lines)


def build_live_settings_script(
    plugin_id: str,
    screen_index: int,
    monitor: Monitor | None,
    settings: WallpaperSettings,
    *,
    fields: set[str] | None = None,
) -> str:
    """Build a PlasmaShell evaluateScript snippet to update live settings on one screen."""
    wanted = fields or {"fps", "scaling", "pause_on_fullscreen", "disable_mouse"}
    matcher = _build_screen_matcher_js(screen_index, monitor)
    writes: list[str] = []
    if "fps" in wanted:
        writes.append(f"    d.writeConfig('Fps', {max(1, int(settings.fps))});")
    if "scaling" in wanted:
        writes.append(f"    d.writeConfig('DisplayMode', {scaling_to_kde_display_mode(settings.scaling)});")
    if "pause_on_fullscreen" in wanted:
        writes.append(f"    d.writeConfig('PauseMode', {settings_to_kde_pause_mode(settings)});")
    if "disable_mouse" in wanted:
        mouse_js = "false" if settings.disable_mouse else "true"
        writes.append(f"    d.writeConfig('MouseInput', {mouse_js});")
    if not writes:
        return ""

    return "\n".join(
        [
            "var allDesktops = desktops();",
            "for (var i = 0; i < allDesktops.length; i++) {",
            "  var d = allDesktops[i];",
            f"  if ({matcher} && d.wallpaperPlugin === {_js_str(plugin_id)}) {{",
            f"    d.currentConfigGroup = ['Wallpaper', {_js_str(plugin_id)}, 'General'];",
            *writes,
            "  }",
            "}",
        ]
    )


def build_audio_script(
    plugin_id: str,
    screen_index: int | None,
    monitor: Monitor | None,
    *,
    silent: bool,
    volume: int,
) -> str:
    """Build a PlasmaShell evaluateScript snippet to update MuteAudio and Volume."""
    vol = max(0, min(100, int(volume)))
    mute_js = "true" if silent or vol <= 0 else "false"
    cond = (
        f"{_build_screen_matcher_js(screen_index, monitor)} && d.wallpaperPlugin === {_js_str(plugin_id)}"
        if screen_index is not None
        else f"d.screen >= 0 && d.wallpaperPlugin === {_js_str(plugin_id)}"
    )
    return "\n".join(
        [
            "var allDesktops = desktops();",
            "for (var i = 0; i < allDesktops.length; i++) {",
            "  var d = allDesktops[i];",
            f"  if ({cond}) {{",
            f"    d.currentConfigGroup = ['Wallpaper', {_js_str(plugin_id)}, 'General'];",
            f"    d.writeConfig('MuteAudio', {mute_js});",
            f"    d.writeConfig('Volume', {0 if (silent or vol <= 0) else vol});",
            "  }",
            "}",
        ]
    )


def build_pause_script(plugin_id: str, paused: bool) -> str:
    """Build a PlasmaShell evaluateScript snippet to set UserPaused on all active screens."""
    val = "true" if paused else "false"
    return "\n".join(
        [
            "var allDesktops = desktops();",
            "for (var i = 0; i < allDesktops.length; i++) {",
            "  var d = allDesktops[i];",
            f"  if (d.screen >= 0 && d.wallpaperPlugin === {_js_str(plugin_id)}) {{",
            f"    d.currentConfigGroup = ['Wallpaper', {_js_str(plugin_id)}, 'General'];",
            f"    d.writeConfig('UserPaused', {val});",
            "  }",
            "}",
        ]
    )


def build_stop_script(
    plugin_id: str,
    screen_index: int | None = None,
    monitor: Monitor | None = None,
    fallback_plugin: str = DEFAULT_FALLBACK_WALLPAPER_PLUGIN,
) -> str:
    """Build a PlasmaShell evaluateScript snippet to restore the default Plasma wallpaper plugin."""
    cond = (
        f"{_build_screen_matcher_js(screen_index, monitor)} && d.wallpaperPlugin === {_js_str(plugin_id)}"
        if screen_index is not None
        else f"d.screen >= 0 && d.wallpaperPlugin === {_js_str(plugin_id)}"
    )
    return "\n".join(
        [
            "var allDesktops = desktops();",
            "for (var i = 0; i < allDesktops.length; i++) {",
            "  var d = allDesktops[i];",
            f"  if ({cond}) {{",
            f"    d.wallpaperPlugin = {_js_str(fallback_plugin)};",
            "  }",
            "}",
        ]
    )


def _evaluate_plasma_script_dbus(script: str) -> bool:
    """Execute a JS snippet via org.kde.PlasmaShell.evaluateScript over session D-Bus."""
    if not script.strip():
        return True
    try:
        import gi

        gi.require_version("Gio", "2.0")
        from gi.repository import Gio, GLib

        conn = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        conn.call_sync(
            PLASMA_SHELL_BUS,
            PLASMA_SHELL_PATH,
            PLASMA_SHELL_IFACE,
            "evaluateScript",
            GLib.Variant("(s)", (script,)),
            None,
            Gio.DBusCallFlags.NONE,
            4000,
            None,
        )
        return True
    except Exception:
        pass

    # Fallback to qdbus6 / qdbus / gdbus CLI if Gio.DBus is unavailable.
    for cmd in (
        ["qdbus6", PLASMA_SHELL_BUS, PLASMA_SHELL_PATH, f"{PLASMA_SHELL_IFACE}.evaluateScript", script],
        ["qdbus", PLASMA_SHELL_BUS, PLASMA_SHELL_PATH, f"{PLASMA_SHELL_IFACE}.evaluateScript", script],
        [
            "gdbus",
            "call",
            "--session",
            "--dest",
            PLASMA_SHELL_BUS,
            "--object-path",
            PLASMA_SHELL_PATH,
            "--method",
            f"{PLASMA_SHELL_IFACE}.evaluateScript",
            script,
        ],
    ):
        try:
            res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=4, check=False)
            if res.returncode == 0:
                return True
        except (OSError, subprocess.SubprocessError):
            continue
    return False


def _call_plugin_dbus(service: str, method: str) -> object | None:
    """Invoke a zero-argument method on the KDE Wallpaper Engine plugin's D-Bus service."""
    if not service:
        return None
    try:
        import gi

        gi.require_version("Gio", "2.0")
        from gi.repository import Gio

        conn = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        res = conn.call_sync(
            service,
            "/WallpaperEngine",
            service,
            method,
            None,
            None,
            Gio.DBusCallFlags.NONE,
            1500,
            None,
        )
        if res is not None and res.n_children() > 0:
            return res.get_child_value(0).unpack()
        return True
    except Exception:
        return None


class KdePlasmaController:
    """Controller implementing the WallpaperEngineController API for KDE Plasma 6."""

    backend_name: str = "kde-plugin"

    def __init__(
        self,
        plugin_info: KdePluginInfo | None = None,
        *,
        wayland_layer: str = "background",
        script_runner: Callable[[str], bool] | None = None,
        monitor_provider: Callable[[], list[Monitor]] | None = None,
    ) -> None:
        self._plugin = plugin_info if plugin_info is not None else find_kde_plugin()
        self._wayland_layer = wayland_layer
        self._run_script = script_runner or _evaluate_plasma_script_dbus
        self._monitor_provider = monitor_provider
        self._active_monitors: set[str] = set()
        self._paused: bool = False
        self._audio_monitor: str = ""

    @property
    def plugin_info(self) -> KdePluginInfo | None:
        return self._plugin

    @property
    def binary(self) -> Path | None:
        """Return the installed KDE plugin path (keeps callers checking `.binary` compatible)."""
        return self._plugin.path if self._plugin is not None else None

    @property
    def wayland_layer(self) -> str:
        return self._wayland_layer

    @wayland_layer.setter
    def wayland_layer(self, value: str) -> None:
        self._wayland_layer = value if value in ("background", "bottom") else "background"

    def _require_plugin(self) -> KdePluginInfo:
        if self._plugin is None:
            raise FileNotFoundError(
                "KDE Plasma Wallpaper Engine plugin not found. "
                "Install wallpaper-engine-kde-plugin-qt6 or switch backend to CLI in Setup assistant."
            )
        return self._plugin

    def _get_monitors(self) -> list[Monitor]:
        if self._monitor_provider is not None:
            return self._monitor_provider()
        from .engine import detect_monitors

        return detect_monitors()

    def _resolve_monitor(self, monitor_name: str) -> tuple[int, Monitor | None]:
        monitors = self._get_monitors()
        # Plasma typically orders primary monitor first or by connector order.
        ordered = sorted(monitors, key=lambda m: (not m.is_primary, m.x, m.y))
        for idx, mon in enumerate(ordered):
            if mon.name == monitor_name:
                return (idx, mon)
        return (0, None)

    def apply(
        self,
        wallpaper: Wallpaper,
        monitor: str,
        settings: WallpaperSettings | None = None,
    ) -> list[str]:
        return self.apply_all({monitor: wallpaper}, settings)

    def apply_all(
        self,
        assignments: dict[str, Wallpaper],
        settings: WallpaperSettings | None = None,
        *,
        settings_by_monitor: dict[str, WallpaperSettings] | None = None,
        audio_monitor: str | None = None,
    ) -> list[str]:
        if not assignments:
            self.stop()
            return []

        plugin = self._require_plugin()
        base_cfg = settings or WallpaperSettings()
        allowed_audio_mon = audio_monitor
        if allowed_audio_mon is None and len(assignments) == 1:
            allowed_audio_mon = next(iter(assignments.keys()))

        scripts: list[str] = []
        for monitor_name, wallpaper in assignments.items():
            mon_cfg = (settings_by_monitor or {}).get(monitor_name, base_cfg)
            is_audio_owner = bool(allowed_audio_mon) and monitor_name == allowed_audio_mon
            eff_silent = mon_cfg.silent or not is_audio_owner or mon_cfg.volume <= 0
            eff_vol = 0 if eff_silent else max(0, min(100, mon_cfg.volume))
            source, workshop_id = format_kde_wallpaper_source(wallpaper)
            steam_lib = infer_steam_library_path(wallpaper.path)
            screen_idx, mon_obj = self._resolve_monitor(monitor_name)
            scripts.append(
                build_apply_script(
                    plugin.plugin_id,
                    screen_idx,
                    mon_obj,
                    source,
                    workshop_id,
                    steam_lib,
                    mon_cfg,
                    effective_silent=eff_silent,
                    effective_volume=eff_vol,
                )
            )

        if not self._run_script("\n".join(scripts)):
            raise RuntimeError("Failed to apply wallpaper via org.kde.PlasmaShell D-Bus")

        self._active_monitors = set(assignments.keys())
        self._audio_monitor = allowed_audio_mon or ""
        self._paused = False
        return ["kde-plasma-plugin", plugin.plugin_id]

    def apply_monitor(
        self,
        monitor: str,
        wallpaper: Wallpaper,
        settings: WallpaperSettings,
        *,
        allow_audio: bool,
    ) -> list[str]:
        plugin = self._require_plugin()
        eff_silent = settings.silent or not allow_audio or settings.volume <= 0
        eff_vol = 0 if eff_silent else max(0, min(100, settings.volume))
        source, workshop_id = format_kde_wallpaper_source(wallpaper)
        steam_lib = infer_steam_library_path(wallpaper.path)
        screen_idx, mon_obj = self._resolve_monitor(monitor)
        script = build_apply_script(
            plugin.plugin_id,
            screen_idx,
            mon_obj,
            source,
            workshop_id,
            steam_lib,
            settings,
            effective_silent=eff_silent,
            effective_volume=eff_vol,
        )
        if not self._run_script(script):
            raise RuntimeError(f"Failed to apply wallpaper on {monitor} via KDE Plasma")

        self._active_monitors.add(monitor)
        if allow_audio:
            self._audio_monitor = monitor
        elif self._audio_monitor == monitor:
            self._audio_monitor = ""
        self._paused = False
        return ["kde-plasma-plugin", plugin.plugin_id, monitor]

    def apply_span(
        self,
        assignments: dict[str, Wallpaper],
        settings: WallpaperSettings | None = None,
        *,
        allow_audio: bool = True,
    ) -> list[str]:
        first_mon = next(iter(assignments.keys()), "") if allow_audio else ""
        return self.apply_all(assignments, settings, audio_monitor=first_mon)

    def stop_monitor(self, monitor: str) -> None:
        if self._plugin is None:
            return
        screen_idx, mon_obj = self._resolve_monitor(monitor)
        script = build_stop_script(self._plugin.plugin_id, screen_idx, mon_obj)
        self._run_script(script)
        self._active_monitors.discard(monitor)
        if self._audio_monitor == monitor:
            self._audio_monitor = ""

    def stop(self) -> None:
        if self._plugin is None:
            return
        self._run_script(build_stop_script(self._plugin.plugin_id))
        self._active_monitors.clear()
        self._audio_monitor = ""
        self._paused = False

    def set_live_audio(self, silent: bool, volume: int, *, monitor: str | None = None) -> bool:
        if self._plugin is None:
            return False
        screen_idx: int | None = None
        mon_obj: Monitor | None = None
        if monitor:
            screen_idx, mon_obj = self._resolve_monitor(monitor)
        script = build_audio_script(self._plugin.plugin_id, screen_idx, mon_obj, silent=silent, volume=volume)
        return self._run_script(script)

    def set_live_audio_routing(
        self,
        audio_monitor: str,
        volume_by_monitor: dict[str, int],
        *,
        silent_by_monitor: dict[str, bool] | None = None,
    ) -> bool:
        if self._plugin is None:
            return False
        monitors = self._active_monitors or set(volume_by_monitor.keys())
        if not monitors:
            return False
        scripts: list[str] = []
        for mon in monitors:
            vol = max(0, min(100, volume_by_monitor.get(mon, 0)))
            mon_silent = bool((silent_by_monitor or {}).get(mon, False))
            eff_silent = (mon != audio_monitor) or mon_silent or vol <= 0
            screen_idx, mon_obj = self._resolve_monitor(mon)
            scripts.append(
                build_audio_script(
                    self._plugin.plugin_id,
                    screen_idx,
                    mon_obj,
                    silent=eff_silent,
                    volume=0 if eff_silent else vol,
                )
            )
        ok = self._run_script("\n".join(scripts))
        if ok:
            self._audio_monitor = audio_monitor
        return ok

    def send_live_settings(
        self,
        monitor: str,
        settings: WallpaperSettings,
        *,
        fields: set[str] | None = None,
    ) -> bool:
        if self._plugin is None:
            return False
        screen_idx, mon_obj = self._resolve_monitor(monitor)
        script = build_live_settings_script(
            self._plugin.plugin_id, screen_idx, mon_obj, settings, fields=fields
        )
        if not script:
            return True
        return self._run_script(script)

    def pause_all(self) -> bool:
        if self._plugin is None:
            return False
        ok = self._run_script(build_pause_script(self._plugin.plugin_id, True))
        if not ok and self._plugin.dbus_service:
            ok = bool(_call_plugin_dbus(self._plugin.dbus_service, "Pause"))
        if ok:
            self._paused = True
        return ok

    def resume_all(self) -> bool:
        if self._plugin is None:
            return False
        ok = self._run_script(build_pause_script(self._plugin.plugin_id, False))
        if not ok and self._plugin.dbus_service:
            ok = bool(_call_plugin_dbus(self._plugin.dbus_service, "Resume"))
        if ok:
            self._paused = False
        return ok

    def is_paused(self) -> bool:
        if self._plugin is not None and self._plugin.dbus_service:
            val = _call_plugin_dbus(self._plugin.dbus_service, "IsPaused")
            if isinstance(val, bool):
                self._paused = val
                return val
        return self._paused

    def is_running(self) -> bool:
        if self._active_monitors:
            return True
        if self._plugin is not None and self._plugin.dbus_service:
            wid = _call_plugin_dbus(self._plugin.dbus_service, "CurrentWorkshopId")
            if isinstance(wid, str) and wid.strip():
                return True
        return False
