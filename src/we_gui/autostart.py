"""XDG autostart desktop entry management and last-state wallpaper restoration."""

from __future__ import annotations

import inspect
import os
import time
from pathlib import Path

from . import APP_ID
from .config import load_config
from .engine import (
    WallpaperEngineController,
    create_engine_controller,
    resolve_backend,
)

_REAL_CLI_CONTROLLER = WallpaperEngineController
from .models import AppConfig, Wallpaper, WallpaperSettings
from .scanner import scan_wallpapers

AUTOSTART_FILENAME = "linux-wallpaperengine-gui-restore.desktop"
LOCAL_BIN_RELPATH = Path(".local") / "bin" / "linux-wallpaperengine-gui"
FALLBACK_EXEC_CMD = "/usr/bin/python3 -m we_gui.main --restore"


def get_autostart_dir() -> Path:
    """Return the XDG autostart directory ($XDG_CONFIG_HOME/autostart or ~/.config/autostart)."""
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg else Path.home() / ".config"
    return base / "autostart"


def get_autostart_file() -> Path:
    """Return the path to the autostart .desktop entry for restoring wallpapers."""
    return get_autostart_dir() / AUTOSTART_FILENAME


def _default_exec_cmd() -> str:
    local_bin = Path.home() / LOCAL_BIN_RELPATH
    if local_bin.is_file():
        return f"{local_bin} --restore"
    return FALLBACK_EXEC_CMD


def is_autostart_enabled() -> bool:
    """Return True if the autostart .desktop entry exists and is not disabled."""
    path = get_autostart_file()
    if not path.is_file():
        return False
    try:
        content = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return False

    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = (part.strip() for part in line.split("=", 1))
        if key == "Hidden" and value.lower() == "true":
            return False
        if key == "X-GNOME-Autostart-enabled" and value.lower() == "false":
            return False
    return True


def enable_autostart(exec_cmd: str | None = None) -> Path:
    """Create or update the XDG autostart .desktop entry and return its path."""
    cmd = exec_cmd.strip() if exec_cmd else _default_exec_cmd()
    entry = "\n".join(
        [
            "[Desktop Entry]",
            "Type=Application",
            "Name=Wallpaper Engine GUI (Restore)",
            "Comment=Restore active Wallpaper Engine wallpapers on login",
            f"Exec={cmd}",
            f"Icon={APP_ID}",
            "Terminal=false",
            "NoDisplay=true",
            "Hidden=false",
            "StartupNotify=false",
            "X-GNOME-Autostart-enabled=true",
            "X-GNOME-Autostart-Delay=2",
            "",
        ]
    )
    path = get_autostart_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(entry, encoding="utf-8")
    return path


def disable_autostart() -> None:
    """Remove the XDG autostart .desktop entry if it exists."""
    get_autostart_file().unlink(missing_ok=True)


def is_running_in_flatpak() -> bool:
    """Return True when running inside a Flatpak sandbox."""
    return Path("/.flatpak-info").is_file()


def _request_portal_background(autostart: bool) -> bool:
    """Request autostart via org.freedesktop.portal.Background inside Flatpak."""
    try:
        import gi

        gi.require_version("Gio", "2.0")
        from gi.repository import Gio, GLib

        conn = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        options = {
            "reason": GLib.Variant("s", "Restore active wallpapers on login"),
            "autostart": GLib.Variant("b", bool(autostart)),
            "background": GLib.Variant("b", True),
            "commandline": GLib.Variant("as", ["linux-wallpaperengine-gui", "--restore"]),
        }
        conn.call_sync(
            "org.freedesktop.portal.Desktop",
            "/org/freedesktop/portal/desktop",
            "org.freedesktop.portal.Background",
            "RequestBackground",
            GLib.Variant("(sa{sv})", ("", options)),
            None,
            Gio.DBusCallFlags.NONE,
            2000,
            None,
        )
        return True
    except Exception:
        return False


def set_autostart(enabled: bool) -> bool:
    """Enable or disable autostart and return the resulting enabled state."""
    if is_running_in_flatpak():
        if _request_portal_background(enabled):
            return bool(enabled)
    if enabled:
        enable_autostart()
    else:
        disable_autostart()
    return is_autostart_enabled()


def _invoke_apply_all(
    controller: WallpaperEngineController,
    assignments: dict[str, Wallpaper],
    default_settings: WallpaperSettings,
    settings_by_monitor: dict[str, WallpaperSettings],
    audio_monitor: str | None,
) -> None:
    try:
        sig = inspect.signature(controller.apply_all)
        params = sig.parameters
        accepts_kwargs = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
    except (TypeError, ValueError):
        params = {}
        accepts_kwargs = False

    kwargs: dict[str, object] = {}
    if accepts_kwargs or "settings_by_monitor" in params:
        kwargs["settings_by_monitor"] = settings_by_monitor
    if accepts_kwargs or "audio_monitor" in params:
        kwargs["audio_monitor"] = audio_monitor

    if kwargs:
        controller.apply_all(assignments, default_settings, **kwargs)
    else:
        controller.apply_all(assignments, default_settings)


def restore_last_state(
    config: AppConfig | None = None,
    *,
    wait_for_displays: bool = False,
) -> int:
    """Restore previously active wallpapers from config.

    Returns the number of displays restored, or 0 if there are no valid saved
    assignments or the linux-wallpaperengine binary cannot be found.
    """
    cfg = config if config is not None else load_config()
    if not cfg.active_wallpapers and not (cfg.span_mode and cfg.span_wallpaper_id):
        return 0

    if (
        WallpaperEngineController is _REAL_CLI_CONTROLLER
        and resolve_backend(getattr(cfg, "backend", "auto"), cfg.binary_path) == "kde-plugin"
    ):
        controller = create_engine_controller(
            cfg.binary_path,
            backend=getattr(cfg, "backend", "auto"),
            wayland_layer=cfg.wayland_layer,
        )
    else:
        controller = WallpaperEngineController(
            cfg.binary_path, wayland_layer=cfg.wayland_layer
        )
    if controller.binary is None:
        return 0

    if wait_for_displays:
        from .engine import detect_monitors

        for _ in range(8):
            if detect_monitors():
                break
            time.sleep(0.5)

    wallpapers = scan_wallpapers(cfg.custom_workshop_dirs)
    wallpapers_by_id = {wp.id: wp for wp in wallpapers}

    if cfg.span_mode and cfg.span_wallpaper_id:
        span_wp = wallpapers_by_id.get(cfg.span_wallpaper_id)
        if span_wp is not None:
            from .engine import detect_monitors
            from .span import prepare_span_wallpapers

            monitors = detect_monitors()
            if len(monitors) >= 2:
                span_assignments, _cropped = prepare_span_wallpapers(span_wp, monitors)
                if span_assignments:
                    span_settings = (
                        cfg.effective_settings(span_wp.id)
                        if hasattr(cfg, "effective_settings")
                        else cfg.default_settings
                    )
                    allow_audio = bool(getattr(cfg, "audio_monitor", ""))
                    controller.apply_span(span_assignments, span_settings, allow_audio=allow_audio)
                    return len(span_assignments)

    if not cfg.active_wallpapers:
        return 0

    assignments: dict[str, Wallpaper] = {}
    settings_by_monitor: dict[str, WallpaperSettings] = {}
    for monitor, wp_id in cfg.active_wallpapers.items():
        if not monitor:
            continue
        wp = wallpapers_by_id.get(wp_id)
        if wp is None:
            continue
        assignments[monitor] = wp
        if hasattr(cfg, "effective_settings"):
            settings_by_monitor[monitor] = cfg.effective_settings(wp.id)
        else:
            settings_by_monitor[monitor] = cfg.default_settings

    if not assignments:
        return 0

    audio_monitor = getattr(cfg, "audio_monitor", None)
    _invoke_apply_all(
        controller,
        assignments,
        cfg.default_settings,
        settings_by_monitor,
        audio_monitor,
    )
    return len(assignments)
