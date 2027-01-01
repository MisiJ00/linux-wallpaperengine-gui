"""CLI and D-Bus remote control service for scripts and WM keybinds."""

from __future__ import annotations

from collections.abc import Callable
import json
from pathlib import Path
import random

from . import APP_ID
from .config import load_config, save_config
from .engine import (
    WallpaperEngineController,
    create_engine_controller,
    detect_monitors,
    resolve_backend,
)

_REAL_CLI_CONTROLLER = WallpaperEngineController
from .importer import import_local_media
from .playlists import get_playlist, pick_next_wallpaper
from .profiles import get_profile, resolve_profile_assignments
from .scanner import scan_wallpapers
from .span import prepare_span_wallpapers

REMOTE_BUS_NAME = APP_ID
REMOTE_OBJECT_PATH = "/io/github/misij00/linux_wallpaperengine_gui/Remote"
REMOTE_INTERFACE = "io.github.misij00.linux_wallpaperengine_gui.Remote"

REMOTE_XML = """
<node>
  <interface name="io.github.misij00.linux_wallpaperengine_gui.Remote">
    <method name="Next">
      <arg type="s" name="monitor" direction="in"/>
      <arg type="b" name="ok" direction="out"/>
      <arg type="s" name="message" direction="out"/>
    </method>
    <method name="Random">
      <arg type="s" name="monitor" direction="in"/>
      <arg type="b" name="ok" direction="out"/>
      <arg type="s" name="message" direction="out"/>
    </method>
    <method name="Pause">
      <arg type="b" name="ok" direction="out"/>
      <arg type="s" name="message" direction="out"/>
    </method>
    <method name="Resume">
      <arg type="b" name="ok" direction="out"/>
      <arg type="s" name="message" direction="out"/>
    </method>
    <method name="TogglePause">
      <arg type="b" name="ok" direction="out"/>
      <arg type="s" name="message" direction="out"/>
    </method>
    <method name="Mute">
      <arg type="b" name="ok" direction="out"/>
      <arg type="s" name="message" direction="out"/>
    </method>
    <method name="Unmute">
      <arg type="b" name="ok" direction="out"/>
      <arg type="s" name="message" direction="out"/>
    </method>
    <method name="ToggleMute">
      <arg type="b" name="ok" direction="out"/>
      <arg type="s" name="message" direction="out"/>
    </method>
    <method name="Stop">
      <arg type="s" name="monitor" direction="in"/>
      <arg type="b" name="ok" direction="out"/>
      <arg type="s" name="message" direction="out"/>
    </method>
    <method name="ApplyWallpaper">
      <arg type="s" name="wallpaper_id" direction="in"/>
      <arg type="s" name="monitor" direction="in"/>
      <arg type="b" name="ok" direction="out"/>
      <arg type="s" name="message" direction="out"/>
    </method>
    <method name="ApplyProfile">
      <arg type="s" name="profile_name" direction="in"/>
      <arg type="b" name="ok" direction="out"/>
      <arg type="s" name="message" direction="out"/>
    </method>
    <method name="GetStatus">
      <arg type="s" name="json_status" direction="out"/>
    </method>
    <method name="ShowWindow">
      <arg type="b" name="ok" direction="out"/>
      <arg type="s" name="message" direction="out"/>
    </method>
    <method name="Quit">
      <arg type="b" name="ok" direction="out"/>
      <arg type="s" name="message" direction="out"/>
    </method>
  </interface>
</node>
"""

CLI_CONTROL_FLAGS: frozenset[str] = frozenset(
    {
        "--help",
        "-h",
        "--status",
        "--json",
        "--pause",
        "--resume",
        "--toggle-pause",
        "--mute",
        "--unmute",
        "--toggle-mute",
        "--next",
        "--random",
        "--stop",
        "--apply",
        "--monitor",
        "--profile",
        "--import",
        "--show",
        "--quit",
    }
)

HELP_TEXT = """Usage: linux-wallpaperengine-gui [OPTIONS]

GUI options:
  --minimized             Start hidden in the system tray (when available)
  --restore               Headlessly restore last active wallpapers and exit

Remote control & CLI options (uses running GUI via D-Bus, or headless fallback):
  --status [--json]       Show current playback status
  --pause                 Pause active wallpapers
  --resume                Resume paused wallpapers
  --toggle-pause          Toggle pause/resume
  --mute                  Mute all displays
  --unmute                Unmute primary/active display
  --toggle-mute           Toggle mute state
  --next [--monitor M]    Advance active playlist on display M
  --random [--monitor M]  Apply a random wallpaper to display M
  --stop [--monitor M]    Stop display M (or all displays)
  --apply ID [--monitor M] Apply wallpaper ID to display M
  --profile NAME          Apply saved multi-monitor profile NAME
  --import FILE           Import local video, GIF, or image file
  --show                  Show the running GUI window
  --quit                  Quit the running GUI
  -h, --help              Show this help message
"""


def is_cli_command(argv: list[str]) -> bool:
    """Return True if argv invokes a CLI/remote command rather than launching the GUI."""
    for arg in argv:
        if arg == "--minimized" or arg == "--restore":
            continue
        if arg in CLI_CONTROL_FLAGS:
            return True
        if arg.startswith("--") and arg.split("=", 1)[0] in CLI_CONTROL_FLAGS:
            return True
    return False


class RemoteControlService:
    """Exports the remote control interface on the session D-Bus."""

    def __init__(
        self,
        handlers: dict[str, Callable[..., object]],
        *,
        dbus_connection: object | None = None,
    ) -> None:
        self._handlers = handlers
        self._conn = dbus_connection
        self._reg_id: int = 0
        self._active: bool = False

    @property
    def active(self) -> bool:
        return self._active

    def start(self) -> bool:
        if self._active:
            return True
        try:
            import gi

            gi.require_version("Gio", "2.0")
            from gi.repository import Gio

            conn = (
                self._conn
                if self._conn is not None
                else Gio.bus_get_sync(Gio.BusType.SESSION, None)
            )
            node_info = Gio.DBusNodeInfo.new_for_xml(REMOTE_XML)
            iface_info = node_info.lookup_interface(REMOTE_INTERFACE)
            self._reg_id = conn.register_object(
                REMOTE_OBJECT_PATH,
                iface_info,
                self._on_method_call,
                None,
                None,
            )
            self._conn = conn
            self._active = True
            return True
        except Exception:
            self.stop()
            return False

    def stop(self) -> None:
        self._active = False
        conn = self._conn
        if conn is not None and self._reg_id:
            try:
                conn.unregister_object(self._reg_id)  # type: ignore[attr-defined]
            except Exception:
                pass
            self._reg_id = 0

    def _on_method_call(
        self,
        _conn: object,
        _sender: str,
        _path: str,
        _iface: str,
        method_name: str,
        params: object,
        invocation: object,
    ) -> None:
        from gi.repository import GLib

        handler = self._handlers.get(method_name)
        if handler is None:
            invocation.return_value(GLib.Variant("(bs)", (False, f"Unknown method: {method_name}")))  # type: ignore[attr-defined]
            return
        try:
            args = params.unpack()  # type: ignore[attr-defined]
            result = handler(*args)
            if method_name == "GetStatus":
                invocation.return_value(GLib.Variant("(s)", (str(result),)))  # type: ignore[attr-defined]
            else:
                ok, msg = result  # type: ignore[misc]
                invocation.return_value(GLib.Variant("(bs)", (bool(ok), str(msg))))  # type: ignore[attr-defined]
        except Exception as exc:
            if method_name == "GetStatus":
                invocation.return_value(
                    GLib.Variant("(s)", (json.dumps({"error": str(exc)}),))
                )  # type: ignore[attr-defined]
            else:
                invocation.return_value(GLib.Variant("(bs)", (False, str(exc))))  # type: ignore[attr-defined]


def _call_dbus(method: str, signature: str = "", args: tuple[object, ...] = ()) -> tuple[bool, object]:
    """Attempt calling the running GUI over D-Bus; return (reachable, result)."""
    try:
        import gi

        gi.require_version("Gio", "2.0")
        from gi.repository import Gio, GLib

        conn = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        param = GLib.Variant(signature, args) if signature else None
        reply = conn.call_sync(
            REMOTE_BUS_NAME,
            REMOTE_OBJECT_PATH,
            REMOTE_INTERFACE,
            method,
            param,
            None,
            Gio.DBusCallFlags.NO_AUTO_START,
            1500,
            None,
        )
        return True, reply.unpack()
    except Exception:
        return False, None


def _parse_cli_args(argv: list[str]) -> tuple[dict[str, object] | None, str]:
    parsed: dict[str, object] = {
        "action": "",
        "value": "",
        "monitor": "",
        "json": False,
    }
    i = 0
    while i < len(argv):
        tok = argv[i]
        if tok in ("-h", "--help"):
            parsed["action"] = "help"
            return parsed, ""
        if tok == "--json":
            parsed["json"] = True
            i += 1
            continue
        if tok == "--monitor":
            if i + 1 >= len(argv) or not argv[i + 1].strip():
                return None, "Missing value for --monitor"
            parsed["monitor"] = argv[i + 1].strip()
            i += 2
            continue
        if tok.startswith("--monitor="):
            val = tok.split("=", 1)[1].strip()
            if not val:
                return None, "Missing value for --monitor"
            parsed["monitor"] = val
            i += 1
            continue
        if tok in ("--apply", "--profile", "--import"):
            if i + 1 >= len(argv) or not argv[i + 1].strip():
                return None, f"Missing value for {tok}"
            parsed["action"] = tok.lstrip("-")
            parsed["value"] = argv[i + 1].strip()
            i += 2
            continue
        if tok.startswith(("--apply=", "--profile=", "--import=")):
            key, val = tok.split("=", 1)
            if not val.strip():
                return None, f"Missing value for {key}"
            parsed["action"] = key.lstrip("-")
            parsed["value"] = val.strip()
            i += 1
            continue
        if tok in (
            "--status",
            "--pause",
            "--resume",
            "--toggle-pause",
            "--mute",
            "--unmute",
            "--toggle-mute",
            "--next",
            "--random",
            "--stop",
            "--show",
            "--quit",
        ):
            parsed["action"] = tok.lstrip("-")
            i += 1
            continue
        return None, f"Unknown option: {tok}"

    if not parsed["action"]:
        if parsed["json"]:
            parsed["action"] = "status"
        else:
            return None, "No command specified (use --help)"
    return parsed, ""


def _resolve_target_monitor(explicit: str, active: dict[str, str], monitors: list[object]) -> str:
    if explicit:
        return explicit
    if active:
        return next(iter(active.keys()))
    if monitors:
        return str(getattr(monitors[0], "name", "DP-1"))
    return "DP-1"


def _run_headless(action: str, value: str, monitor: str, as_json: bool) -> tuple[int, str]:
    cfg = load_config()
    if (
        WallpaperEngineController is _REAL_CLI_CONTROLLER
        and resolve_backend(getattr(cfg, "backend", "auto"), cfg.binary_path) == "kde-plugin"
    ):
        ctrl = create_engine_controller(
            cfg.binary_path,
            backend=getattr(cfg, "backend", "auto"),
            wayland_layer=cfg.wayland_layer,
        )
    else:
        ctrl = WallpaperEngineController(cfg.binary_path, wayland_layer=cfg.wayland_layer)
    running = ctrl.is_running()

    if action == "status":
        payload = {
            "running": running,
            "paused": ctrl.is_paused(),
            "active_wallpapers": dict(cfg.active_wallpapers),
            "audio_monitor": cfg.audio_monitor,
            "active_playlists": dict(cfg.active_playlists),
            "active_profile": cfg.active_profile,
            "span_mode": cfg.span_mode,
            "span_wallpaper_id": cfg.span_wallpaper_id,
        }
        if as_json:
            return 0, json.dumps(payload, indent=2)
        state = "running" if running else "stopped"
        if cfg.active_wallpapers:
            items = ", ".join(f"{m}={w}" for m, w in cfg.active_wallpapers.items())
            return 0, f"{state}: {items}"
        return 0, state

    if action == "pause":
        if not running:
            return 1, "No running wallpaper to pause"
        ok = ctrl.pause_all()
        return (0, "Paused") if ok else (1, "Failed to pause")

    if action == "resume":
        if not running:
            return 1, "No running wallpaper to resume"
        ok = ctrl.resume_all()
        return (0, "Resumed") if ok else (1, "Failed to resume")

    if action == "toggle-pause":
        if not running:
            return 1, "No running wallpaper"
        ok = ctrl.resume_all() if ctrl.is_paused() else ctrl.pause_all()
        return (0, "Resumed" if not ctrl.is_paused() else "Paused") if ok else (1, "Failed to toggle pause")

    if action in ("mute", "unmute", "toggle-mute"):
        should_mute = (
            True
            if action == "mute"
            else (False if action == "unmute" else bool(cfg.audio_monitor))
        )
        if should_mute:
            cfg.audio_monitor = ""
            save_config(cfg)
            ctrl.set_live_audio(True, 0)
            return 0, "Muted"
        target_mon = _resolve_target_monitor(monitor, cfg.active_wallpapers, detect_monitors())
        cfg.audio_monitor = target_mon
        wid = cfg.active_wallpapers.get(target_mon)
        vol = cfg.effective_settings(wid).volume if wid else cfg.default_settings.volume
        save_config(cfg)
        ctrl.set_live_audio_routing(
            target_mon,
            {m: cfg.effective_settings(w).volume for m, w in cfg.active_wallpapers.items()},
            silent_by_monitor={m: (m != target_mon) for m in cfg.active_wallpapers},
        )
        return 0, f"Unmuted {target_mon} ({vol}%)"

    if action == "stop":
        if monitor:
            ctrl.stop_monitor(monitor)
            cfg.active_wallpapers.pop(monitor, None)
            cfg.active_playlists.pop(monitor, None)
            if cfg.audio_monitor == monitor:
                cfg.audio_monitor = ""
            save_config(cfg)
            return 0, f"Stopped {monitor}"
        ctrl.stop()
        cfg.active_wallpapers.clear()
        cfg.active_playlists.clear()
        cfg.span_mode = False
        cfg.span_wallpaper_id = ""
        save_config(cfg)
        return 0, "Stopped all displays"

    if action in ("show", "quit"):
        return 1, "GUI is not running"

    if ctrl.binary is None:
        return 1, "linux-wallpaperengine binary not found"

    wallpapers = scan_wallpapers(cfg.custom_workshop_dirs)
    by_id = {wp.id: wp for wp in wallpapers}
    monitors = detect_monitors()

    if action == "next":
        target_mon = monitor or (next(iter(cfg.active_playlists.keys()), ""))
        pl_name = cfg.active_playlists.get(target_mon, "")
        pl = get_playlist(cfg, pl_name) if pl_name else None
        if pl is None:
            return 1, "No active playlist"
        next_id = pick_next_wallpaper(pl, cfg.active_wallpapers.get(target_mon), set(by_id.keys()))
        if not next_id or next_id not in by_id:
            return 1, "No wallpapers available in active playlist"
        wp = by_id[next_id]
        cfg.active_wallpapers[target_mon] = wp.id
        cfg.span_mode = False
        cfg.span_wallpaper_id = ""
        save_config(cfg)
        ctrl.apply_monitor(
            target_mon,
            wp,
            cfg.effective_settings(wp.id),
            allow_audio=(cfg.audio_monitor == target_mon),
        )
        return 0, f"{pl.name}: {wp.title}"

    if action == "random":
        if not wallpapers:
            return 1, "No wallpapers found"
        target_mon = _resolve_target_monitor(monitor, cfg.active_wallpapers, monitors)
        cur = cfg.active_wallpapers.get(target_mon)
        pool = [w for w in wallpapers if w.id != cur] if len(wallpapers) > 1 and cur else wallpapers
        wp = random.choice(pool)
        cfg.active_wallpapers[target_mon] = wp.id
        cfg.span_mode = False
        cfg.span_wallpaper_id = ""
        save_config(cfg)
        ctrl.apply_monitor(
            target_mon,
            wp,
            cfg.effective_settings(wp.id),
            allow_audio=(cfg.audio_monitor == target_mon),
        )
        return 0, f"Applied {wp.title} to {target_mon}"

    if action == "apply":
        wp = by_id.get(value)
        if wp is None:
            return 1, f"Wallpaper '{value}' not found"
        target_mon = _resolve_target_monitor(monitor, cfg.active_wallpapers, monitors)
        cfg.active_wallpapers[target_mon] = wp.id
        cfg.span_mode = False
        cfg.span_wallpaper_id = ""
        save_config(cfg)
        ctrl.apply_monitor(
            target_mon,
            wp,
            cfg.effective_settings(wp.id),
            allow_audio=(cfg.audio_monitor == target_mon),
        )
        return 0, f"Applied {wp.title} to {target_mon}"

    if action == "profile":
        prof = get_profile(cfg, value)
        if prof is None:
            return 1, f"Profile '{value}' not found"
        if prof.span_mode and prof.span_wallpaper_id and prof.span_wallpaper_id in by_id:
            wp = by_id[prof.span_wallpaper_id]
            span_assignments, _cropped = prepare_span_wallpapers(wp, monitors)
            if span_assignments:
                cfg.active_profile = prof.name
                cfg.span_mode = True
                cfg.span_wallpaper_id = wp.id
                cfg.active_wallpapers = {m: wp.id for m in span_assignments}
                save_config(cfg)
                ctrl.apply_span(
                    span_assignments,
                    cfg.effective_settings(wp.id),
                    allow_audio=bool(prof.audio_monitor),
                )
                return 0, f"Applied profile {prof.name} (span)"
        assignments, audio_mon, pls, _warnings = resolve_profile_assignments(
            prof, [m.name for m in monitors], by_id, {p.name for p in cfg.playlists}
        )
        if not assignments:
            return 1, f"Profile '{value}' has no available wallpapers"
        cfg.active_profile = prof.name
        cfg.active_wallpapers = {m: w.id for m, w in assignments.items()}
        cfg.audio_monitor = audio_mon
        cfg.active_playlists = pls
        cfg.span_mode = False
        cfg.span_wallpaper_id = ""
        save_config(cfg)
        ctrl.apply_all(
            assignments,
            cfg.default_settings,
            settings_by_monitor={m: cfg.effective_settings(w.id) for m, w in assignments.items()},
            audio_monitor=audio_mon,
        )
        return 0, f"Applied profile {prof.name}"

    return 1, f"Unsupported action: {action}"


def run_cli_command(argv: list[str]) -> tuple[int, str]:
    """Execute a CLI remote control command; returns (exit_code, output_text)."""
    parsed, err = _parse_cli_args(argv)
    if parsed is None:
        return 1, err

    action = str(parsed["action"])
    value = str(parsed["value"])
    monitor = str(parsed["monitor"])
    as_json = bool(parsed["json"])

    if action == "help":
        return 0, HELP_TEXT.strip()

    if action == "import":
        try:
            wp = import_local_media(Path(value))
            return 0, f"Imported {wp.title} ({wp.id})"
        except Exception as exc:
            return 1, str(exc)

    method_map: dict[str, tuple[str, str, tuple[object, ...]]] = {
        "next": ("Next", "(s)", (monitor,)),
        "random": ("Random", "(s)", (monitor,)),
        "pause": ("Pause", "", ()),
        "resume": ("Resume", "", ()),
        "toggle-pause": ("TogglePause", "", ()),
        "mute": ("Mute", "", ()),
        "unmute": ("Unmute", "", ()),
        "toggle-mute": ("ToggleMute", "", ()),
        "stop": ("Stop", "(s)", (monitor,)),
        "apply": ("ApplyWallpaper", "(ss)", (value, monitor)),
        "profile": ("ApplyProfile", "(s)", (value,)),
        "status": ("GetStatus", "", ()),
        "show": ("ShowWindow", "", ()),
        "quit": ("Quit", "", ()),
    }

    if action in method_map:
        m_name, sig, m_args = method_map[action]
        reachable, reply = _call_dbus(m_name, sig, m_args)
        if reachable and reply is not None:
            if action == "status":
                raw_json = str(reply[0])  # type: ignore[index]
                if as_json:
                    return 0, raw_json
                try:
                    data = json.loads(raw_json)
                    state = "running" if data.get("running") else "stopped"
                    if data.get("paused"):
                        state += f" (paused: {data.get('pause_reason') or 'Manual'})"
                    return 0, state
                except Exception:
                    return 0, raw_json
            ok, msg = reply  # type: ignore[misc]
            return (0 if ok else 1), str(msg)

    return _run_headless(action, value, monitor, as_json)
