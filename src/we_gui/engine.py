"""Controller for linux-wallpaperengine binary and monitor detection."""

from __future__ import annotations

import os
import re
import shutil
import signal
import socket
import subprocess
import threading
import time
from dataclasses import replace
from pathlib import Path

from .config import get_config_dir
from .models import Monitor, Wallpaper, WallpaperSettings

_ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;]*[a-zA-Z]")
# Linux /proc/<pid>/comm truncates process names to 15 chars, so `pkill -x linux-wallpaperengine`
# never matches. Match the full argv while excluding `linux-wallpaperengine-gui`.
ENGINE_PROC_PATTERN = r"(^|/)linux-wallpaperengine(\s|$)"
LIVE_AUDIO_LAUNCH_VOLUME = 100
_ENGINE_BIN_NAMES = ("linux-wallpaperengine", "linux-wallpaper")
_CLIENT_ID_RE = re.compile(r"^Client #(\d+)")
_SINK_INPUT_ID_RE = re.compile(r"^Sink Input #(\d+)")
_SINK_INPUT_CLIENT_RE = re.compile(r"^Client:\s*(\d+)")
_SINK_INPUT_PID_RE = re.compile(r'application\.process\.id\s*=\s*"(\d+)"')
_PW_SEC_PID_RE = re.compile(r'pipewire\.sec\.pid\s*=\s*"(\d+)"')
_PW_CLIENT_ID_RE = re.compile(r'client\.id\s*=\s*"(\d+)"')
_OBJECT_ID_RE = re.compile(r'object\.id\s*=\s*"(\d+)"')
_SINK_INPUT_BIN_RE = re.compile(r'application\.process\.binary\s*=\s*"([^"]+)"')
_SINK_INPUT_APP_RE = re.compile(r'application\.name\s*=\s*"([^"]+)"')
_SINK_INPUT_NODE_RE = re.compile(r'node\.name\s*=\s*"([^"]+)"')
_POSITION_RE = re.compile(r"^\s*Position:\s*(-?\d+)\s*,\s*(-?\d+)", re.IGNORECASE)
_MODE_RES_RE = re.compile(r"^\s*(\d+)x(\d+)\b.*\(.*current.*\)", re.IGNORECASE)
_XRANDR_GEOM_RE = re.compile(r"\b(\d+)x(\d+)\+(-?\d+)\+(-?\d+)\b")
_KSCREEN_OUTPUT_RE = re.compile(r"^Output:\s+\d+\s+(\S+)")
_KSCREEN_GEOM_RE = re.compile(r"^\s*Geometry:\s*(-?\d+)\s*,\s*(-?\d+)\s+(\d+)x(\d+)", re.IGNORECASE)
_KSCREEN_PRIORITY_RE = re.compile(r"^\s*priority\s+(\d+)", re.IGNORECASE)
_SCREEN_ROOT_RE = re.compile(r"--screen-root\s+(\S+)")

FALLBACK_BINARY_PATHS: tuple[Path, ...] = (
    Path("/app/bin/linux-wallpaperengine"),
    Path("/usr/local/bin/linux-wallpaperengine"),
    Path("/usr/bin/linux-wallpaperengine"),
    Path.home() / "linux-wallpaperengine/build/output/linux-wallpaperengine",
)


def find_engine_binary(configured_path: str = "") -> Path | None:
    """Locate the linux-wallpaperengine executable."""
    if configured_path:
        p = Path(configured_path).expanduser()
        if p.is_file():
            return p

    which = shutil.which("linux-wallpaperengine")
    if which:
        return Path(which)

    for candidate in FALLBACK_BINARY_PATHS:
        if candidate.is_file():
            return candidate

    return None


def detect_monitors() -> list[Monitor]:
    """Detect connected displays across KDE Plasma, COSMIC, wlroots, X11, GDK4, and DRM."""
    from .kde_backend import is_kde_plasma_session

    if is_kde_plasma_session():
        monitors = _detect_via_kscreen_doctor()
        if monitors:
            return monitors

    monitors = _detect_via_cosmic_randr()
    if monitors:
        return monitors

    monitors = _detect_via_wlr_randr()
    if monitors:
        return monitors

    if not is_kde_plasma_session():
        monitors = _detect_via_kscreen_doctor()
        if monitors:
            return monitors

    monitors = _detect_via_xrandr()
    if monitors:
        return monitors

    monitors = _detect_via_gdk()
    if monitors:
        return monitors

    return _detect_via_drm()


def _detect_via_kscreen_doctor() -> list[Monitor]:
    if not shutil.which("kscreen-doctor"):
        return []
    try:
        out = subprocess.check_output(["kscreen-doctor", "-o"], text=True, stderr=subprocess.DEVNULL)
    except Exception:
        return []
    return _parse_kscreen_doctor_output(out)


def _parse_kscreen_doctor_output(out: str) -> list[Monitor]:
    monitors: list[Monitor] = []
    current: dict[str, object] | None = None

    def flush() -> None:
        if current is None:
            return
        if not current["enabled"] or not current["connected"]:
            return
        monitors.append(
            Monitor(
                name=str(current["name"]),
                description="",
                is_primary=bool(current["primary"]),
                x=int(current["x"]),  # type: ignore[arg-type]
                y=int(current["y"]),  # type: ignore[arg-type]
                width=int(current["w"]),  # type: ignore[arg-type]
                height=int(current["h"]),  # type: ignore[arg-type]
            )
        )

    for raw_line in out.splitlines():
        line = _strip_ansi(raw_line).strip()
        if not line:
            continue
        m_out = _KSCREEN_OUTPUT_RE.match(line)
        if m_out:
            flush()
            current = {
                "name": m_out.group(1),
                "enabled": False,
                "connected": False,
                "primary": False,
                "x": 0,
                "y": 0,
                "w": 0,
                "h": 0,
            }
            continue
        if current is None:
            continue
        low = line.lower()
        if low == "enabled":
            current["enabled"] = True
        elif low == "disabled":
            current["enabled"] = False
        elif low == "connected":
            current["connected"] = True
        elif low == "disconnected":
            current["connected"] = False
        else:
            m_prio = _KSCREEN_PRIORITY_RE.match(line)
            if m_prio and int(m_prio.group(1)) == 1:
                current["primary"] = True
                continue
            m_geom = _KSCREEN_GEOM_RE.match(line)
            if m_geom:
                current["x"] = int(m_geom.group(1))
                current["y"] = int(m_geom.group(2))
                current["w"] = int(m_geom.group(3))
                current["h"] = int(m_geom.group(4))
    flush()

    if monitors and not any(m.is_primary for m in monitors):
        first = monitors[0]
        monitors[0] = Monitor(
            name=first.name,
            description=first.description,
            is_primary=True,
            x=first.x,
            y=first.y,
            width=first.width,
            height=first.height,
        )
    return monitors


def _strip_ansi(text: str) -> str:
    return _ANSI_ESCAPE_RE.sub("", text)


def _detect_via_cosmic_randr() -> list[Monitor]:
    if not shutil.which("cosmic-randr"):
        return []
    try:
        out = subprocess.check_output(["cosmic-randr", "list"], text=True, stderr=subprocess.DEVNULL)
    except Exception:
        return []

    monitors: list[Monitor] = []
    current: dict[str, object] | None = None

    def flush() -> None:
        if current is None:
            return
        monitors.append(
            Monitor(
                name=str(current["name"]),
                description=str(current["desc"]),
                is_primary=len(monitors) == 0,
                x=int(current["x"]),  # type: ignore[arg-type]
                y=int(current["y"]),  # type: ignore[arg-type]
                width=int(current["w"]),  # type: ignore[arg-type]
                height=int(current["h"]),  # type: ignore[arg-type]
            )
        )

    for raw_line in out.splitlines():
        line = _strip_ansi(raw_line)
        if line and not line[0].isspace():
            flush()
            current = None
            if "(disabled)" in line.lower():
                continue
            parts = line.split()
            if parts:
                current = {
                    "name": parts[0],
                    "desc": " ".join(parts[1:]).strip("()"),
                    "x": 0,
                    "y": 0,
                    "w": 0,
                    "h": 0,
                }
        elif current is not None:
            m_pos = _POSITION_RE.match(line)
            if m_pos:
                current["x"] = int(m_pos.group(1))
                current["y"] = int(m_pos.group(2))
            else:
                m_mode = _MODE_RES_RE.match(line)
                if m_mode:
                    current["w"] = int(m_mode.group(1))
                    current["h"] = int(m_mode.group(2))
    flush()
    return monitors


def _detect_via_wlr_randr() -> list[Monitor]:
    if not shutil.which("wlr-randr"):
        return []
    try:
        out = subprocess.check_output(["wlr-randr"], text=True, stderr=subprocess.DEVNULL)
    except Exception:
        return []

    monitors: list[Monitor] = []
    current: dict[str, object] | None = None

    def flush() -> None:
        if current is None:
            return
        monitors.append(
            Monitor(
                name=str(current["name"]),
                description=str(current["desc"]),
                is_primary=len(monitors) == 0,
                x=int(current["x"]),  # type: ignore[arg-type]
                y=int(current["y"]),  # type: ignore[arg-type]
                width=int(current["w"]),  # type: ignore[arg-type]
                height=int(current["h"]),  # type: ignore[arg-type]
            )
        )

    for line in out.splitlines():
        if line and not line[0].isspace():
            flush()
            current = None
            parts = line.split()
            if parts:
                current = {
                    "name": parts[0],
                    "desc": " ".join(parts[1:]).strip('"'),
                    "x": 0,
                    "y": 0,
                    "w": 0,
                    "h": 0,
                }
        elif current is not None:
            m_pos = _POSITION_RE.match(line)
            if m_pos:
                current["x"] = int(m_pos.group(1))
                current["y"] = int(m_pos.group(2))
            else:
                m_mode = _MODE_RES_RE.match(line)
                if m_mode:
                    current["w"] = int(m_mode.group(1))
                    current["h"] = int(m_mode.group(2))
    flush()
    return monitors


def _detect_via_xrandr() -> list[Monitor]:
    if not shutil.which("xrandr"):
        return []
    try:
        out = subprocess.check_output(["xrandr", "--query"], text=True, stderr=subprocess.DEVNULL)
    except Exception:
        return []

    monitors: list[Monitor] = []
    for line in out.splitlines():
        if " connected" in line:
            parts = line.split()
            name = parts[0]
            is_primary = "primary" in parts
            w = h = x = y = 0
            m_geom = _XRANDR_GEOM_RE.search(line)
            if m_geom:
                w = int(m_geom.group(1))
                h = int(m_geom.group(2))
                x = int(m_geom.group(3))
                y = int(m_geom.group(4))
            monitors.append(Monitor(name=name, is_primary=is_primary, x=x, y=y, width=w, height=h))
    return monitors


def _detect_via_gdk() -> list[Monitor]:
    """Detect connected displays via GTK4/GDK4 (works inside Flatpak sandboxes)."""
    if not (os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY")):
        return []
    try:
        import gi

        gi.require_version("Gdk", "4.0")
        from gi.repository import Gdk

        display = Gdk.Display.get_default()
        if display is None:
            return []
        model = display.get_monitors()
        monitors: list[Monitor] = []
        for i in range(model.get_n_items()):
            mon = model.get_item(i)
            if mon is None:
                continue
            geom = mon.get_geometry()
            name = (mon.get_connector() or "").strip() or f"Display-{i + 1}"
            desc = (mon.get_description() or mon.get_model() or "").strip()
            monitors.append(
                Monitor(
                    name=name,
                    description=desc,
                    is_primary=(i == 0),
                    x=int(geom.x),
                    y=int(geom.y),
                    width=int(geom.width),
                    height=int(geom.height),
                )
            )
        return monitors
    except Exception:
        return []


def _detect_via_drm() -> list[Monitor]:
    monitors: list[Monitor] = []
    drm_root = Path("/sys/class/drm")
    if not drm_root.is_dir():
        return monitors
    for status in sorted(drm_root.glob("card*-*/status")):
        try:
            if status.read_text().strip() == "connected":
                connector = status.parent.name.split("-", 1)[1]
                monitors.append(Monitor(name=connector, is_primary=len(monitors) == 0))
        except OSError:
            continue
    return monitors


def parse_pactl_clients(output: str) -> tuple[dict[int, int], dict[int, int]]:
    """Map pactl client IDs and PipeWire object.ids to process IDs."""
    client_pids: dict[int, int] = {}
    pw_client_pids: dict[int, int] = {}
    current_client_id: int | None = None
    current_app_pid: int | None = None
    current_sec_pid: int | None = None
    current_object_id: int | None = None

    def flush() -> None:
        if current_client_id is None:
            return
        pid = current_app_pid if current_app_pid is not None else current_sec_pid
        if pid is not None:
            client_pids[current_client_id] = pid
            if current_object_id is not None:
                pw_client_pids[current_object_id] = pid

    for raw_line in output.splitlines():
        line = raw_line.strip()
        m_cid = _CLIENT_ID_RE.match(line)
        if m_cid:
            flush()
            current_client_id = int(m_cid.group(1))
            current_app_pid = None
            current_sec_pid = None
            current_object_id = None
            continue
        if current_client_id is None:
            continue
        m_pid = _SINK_INPUT_PID_RE.search(line)
        if m_pid:
            current_app_pid = int(m_pid.group(1))
        m_sec = _PW_SEC_PID_RE.search(line)
        if m_sec:
            current_sec_pid = int(m_sec.group(1))
        m_obj = _OBJECT_ID_RE.search(line)
        if m_obj:
            current_object_id = int(m_obj.group(1))

    flush()
    return client_pids, pw_client_pids


def parse_pactl_sink_input_pids(
    output: str,
    client_pids: dict[int, int] | None = None,
    pw_client_pids: dict[int, int] | None = None,
) -> list[tuple[int, int | None, bool]]:
    """Return (sink_input_id, resolved_pid, is_engine_name) tuples from pactl sink-inputs."""
    entries: list[tuple[int, int | None, bool]] = []
    current_id: int | None = None
    current_pid: int | None = None
    current_client: int | None = None
    current_pw_client_id: int | None = None
    current_bin: str = ""
    current_app: str = ""
    current_node: str = ""

    def flush() -> None:
        if current_id is None:
            return
        resolved_pid = current_pid
        if resolved_pid is None and client_pids and current_client is not None:
            resolved_pid = client_pids.get(current_client)
        if resolved_pid is None and pw_client_pids and current_pw_client_id is not None:
            resolved_pid = pw_client_pids.get(current_pw_client_id)
        is_engine_name = (
            current_bin in _ENGINE_BIN_NAMES
            or current_app in _ENGINE_BIN_NAMES
            or current_node in _ENGINE_BIN_NAMES
        )
        entries.append((current_id, resolved_pid, is_engine_name))

    for raw_line in output.splitlines():
        line = raw_line.strip()
        m_id = _SINK_INPUT_ID_RE.match(line)
        if m_id:
            flush()
            current_id = int(m_id.group(1))
            current_pid = None
            current_client = None
            current_pw_client_id = None
            current_bin = ""
            current_app = ""
            current_node = ""
            continue
        if current_id is None:
            continue
        m_client = _SINK_INPUT_CLIENT_RE.match(line)
        if m_client:
            current_client = int(m_client.group(1))
        m_pw_client = _PW_CLIENT_ID_RE.search(line)
        if m_pw_client:
            current_pw_client_id = int(m_pw_client.group(1))
        m_pid = _SINK_INPUT_PID_RE.search(line)
        if m_pid:
            current_pid = int(m_pid.group(1))
        m_bin = _SINK_INPUT_BIN_RE.search(line)
        if m_bin:
            current_bin = m_bin.group(1)
        m_app = _SINK_INPUT_APP_RE.search(line)
        if m_app:
            current_app = m_app.group(1)
        m_node = _SINK_INPUT_NODE_RE.search(line)
        if m_node:
            current_node = m_node.group(1)

    flush()
    return entries


def parse_pactl_sink_inputs(
    output: str,
    target_pids: set[int] | None = None,
    client_pids: dict[int, int] | None = None,
    pw_client_pids: dict[int, int] | None = None,
) -> list[int]:
    """Return PulseAudio/PipeWire sink-input IDs belonging to linux-wallpaperengine."""
    entries = parse_pactl_sink_input_pids(output, client_pids, pw_client_pids)
    matched: list[int] = []
    for sink_id, resolved_pid, is_engine_name in entries:
        if target_pids is not None:
            if resolved_pid is not None and resolved_pid in target_pids:
                matched.append(sink_id)
        elif is_engine_name:
            matched.append(sink_id)
    return matched


def get_control_socket_paths(pid: int) -> list[Path]:
    """Return candidate per-PID Unix datagram control socket paths."""
    name = f"linux-wallpaperengine-{pid}.sock"
    paths: list[Path] = []
    runtime_dir = os.environ.get("XDG_RUNTIME_DIR")
    if runtime_dir:
        candidate = Path(runtime_dir) / name
        if len(str(candidate).encode("utf-8")) < 108:
            paths.append(candidate)
    tmp_path = Path("/tmp") / name
    if tmp_path not in paths:
        paths.append(tmp_path)
    return paths


def format_live_settings_message(
    settings: WallpaperSettings, *, fields: set[str] | None = None
) -> bytes:
    """Serialize live runtime settings into newline-separated key=value commands."""
    selected = (
        {"fps", "scaling", "pause_on_fullscreen", "automute"}
        if fields is None
        else fields
    )
    lines: list[str] = []
    if "fps" in selected:
        lines.append(f"fps={max(1, int(settings.fps))}")
    if "scaling" in selected and settings.scaling in ("default", "fill", "fit", "stretch"):
        lines.append(f"scaling={settings.scaling}")
    if "pause_on_fullscreen" in selected:
        lines.append(f"pause_on_fullscreen={'0' if settings.no_fullscreen_pause else '1'}")
    if "automute" in selected:
        lines.append(f"automute={'0' if settings.no_automute else '1'}")
    if not lines:
        return b""
    return ("\n".join(lines) + "\n").encode("utf-8")


def parse_engine_launch_audio(args: list[str]) -> tuple[bool, int]:
    """Return (launched_silent, launch_volume) parsed from a running engine's argv."""
    silent = False
    volume: int | None = None
    i = 0
    while i < len(args):
        tok = args[i]
        if tok in ("-s", "--silent"):
            silent = True
        elif tok in ("-v", "--volume") and i + 1 < len(args):
            try:
                volume = max(0, min(128, int(args[i + 1])))
            except ValueError:
                pass
            i += 1
        elif tok.startswith("--volume="):
            try:
                volume = max(0, min(128, int(tok.split("=", 1)[1])))
            except ValueError:
                pass
        i += 1
    if silent:
        return (True, 0)
    if volume is None:
        return (False, 15)
    return (volume <= 0, volume)


def _read_pid_cmdline(pid: int) -> list[str] | None:
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        return None
    if not raw:
        return None
    parts = [chunk.decode("utf-8", errors="ignore") for chunk in raw.split(b"\x00")]
    if parts and parts[-1] == "":
        parts.pop()
    return parts or None


_LAYER_SUPPORT_CACHE: dict[tuple[str, int], bool] = {}


def _supports_layer_flag(binary: Path) -> bool:
    """Return True if the linux-wallpaperengine binary supports the --layer flag."""
    try:
        st = binary.stat()
    except OSError:
        return False
    cache_key = (str(binary), int(st.st_mtime_ns))
    cached = _LAYER_SUPPORT_CACHE.get(cache_key)
    if cached is not None:
        return cached
    try:
        res = subprocess.run(
            [str(binary), "--help"],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
        supported = "--layer" in (res.stdout or "") or "--layer" in (res.stderr or "")
    except Exception:
        supported = False
    _LAYER_SUPPORT_CACHE[cache_key] = supported
    return supported


class WallpaperEngineController:
    """Manages launching, seamlessly switching, and controlling linux-wallpaperengine."""

    backend_name: str = "cli"

    def __init__(
        self,
        configured_binary: str = "",
        *,
        wayland_layer: str = "background",
    ) -> None:
        self._configured_binary = configured_binary
        self._wayland_layer: str = (
            wayland_layer if wayland_layer in ("background", "bottom") else "background"
        )
        self._launch_volume: int = 0
        self._launched_silent: bool = True
        self._audio_monitor: str = ""
        self._monitor_pids: dict[str, int] = {}
        self._desired_audio: dict[int, tuple[bool, int]] = {}
        self._audio_lock = threading.Lock()
        self._paused: bool = False

    @property
    def wayland_layer(self) -> str:
        return self._wayland_layer

    @wayland_layer.setter
    def wayland_layer(self, value: str) -> None:
        if value in ("background", "bottom"):
            self._wayland_layer = value

    @property
    def binary(self) -> Path | None:
        return find_engine_binary(self._configured_binary)

    @staticmethod
    def _pactl_env() -> dict[str, str]:
        env = dict(os.environ)
        env["LC_ALL"] = "C"
        return env

    def _inspect_pid_audio(self, pid: int) -> tuple[bool, int]:
        args = _read_pid_cmdline(pid)
        if args is not None:
            return parse_engine_launch_audio(args)
        return (self._launched_silent, self._launch_volume)

    def _fetch_pactl_entries(
        self, env: dict[str, str]
    ) -> list[tuple[int, int | None, bool]] | None:
        client_pids: dict[int, int] = {}
        pw_client_pids: dict[int, int] = {}
        try:
            clients_out = subprocess.check_output(
                ["pactl", "list", "clients"],
                text=True,
                stderr=subprocess.DEVNULL,
                env=env,
                timeout=2.0,
            )
            client_pids, pw_client_pids = parse_pactl_clients(clients_out)
        except Exception:
            pass

        try:
            sink_out = subprocess.check_output(
                ["pactl", "list", "sink-inputs"],
                text=True,
                stderr=subprocess.DEVNULL,
                env=env,
                timeout=2.0,
            )
        except Exception:
            return None

        return parse_pactl_sink_input_pids(sink_out, client_pids, pw_client_pids)

    @staticmethod
    def _apply_sink_input_audio(
        sink_id: int, silent: bool, volume: int, base_volume: int, env: dict[str, str]
    ) -> bool:
        eff_silent = silent or volume <= 0
        if eff_silent:
            r_mute = subprocess.run(
                ["pactl", "set-sink-input-mute", str(sink_id), "1"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=env,
                check=False,
                timeout=2.0,
            )
            # Zero volume as well so PulseAudioPlayingDetector (which checks volume, not mute)
            # never treats a muted monitor as active audio and automutes the active monitor.
            r_vol = subprocess.run(
                ["pactl", "set-sink-input-volume", str(sink_id), "0%"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=env,
                check=False,
                timeout=2.0,
            )
            return r_mute.returncode == 0 and r_vol.returncode == 0

        base = base_volume if base_volume > 0 else LIVE_AUDIO_LAUNCH_VOLUME
        vol_pct = max(0, min(200, round(max(0, min(100, volume)) * 100 / base)))
        # Set target volume before unmuting to avoid a brief full-volume spike.
        r_vol = subprocess.run(
            ["pactl", "set-sink-input-volume", str(sink_id), f"{vol_pct}%"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=env,
            check=False,
            timeout=2.0,
        )
        r_mute = subprocess.run(
            ["pactl", "set-sink-input-mute", str(sink_id), "0"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=env,
            check=False,
            timeout=2.0,
        )
        return r_vol.returncode == 0 and r_mute.returncode == 0

    def _apply_initial_live_audio(
        self, procs_by_pid: dict[int, subprocess.Popen[bytes]], sync_deadline: float
    ) -> None:
        if not procs_by_pid:
            return
        env = self._pactl_env()
        pending = set(procs_by_pid.keys())

        def apply_once() -> None:
            entries = self._fetch_pactl_entries(env)
            if not entries:
                return
            by_pid: dict[int, list[int]] = {}
            for sink_id, resolved_pid, _is_engine in entries:
                if resolved_pid in pending:
                    by_pid.setdefault(resolved_pid, []).append(sink_id)
            for pid, sink_ids in by_pid.items():
                with self._audio_lock:
                    desired = self._desired_audio.get(pid)
                if desired is None:
                    pending.discard(pid)
                    continue
                eff_silent, vol = desired
                _launched_silent, base_vol = self._inspect_pid_audio(pid)
                ok = True
                for sid in sink_ids:
                    if not self._apply_sink_input_audio(sid, eff_silent, vol, base_vol, env):
                        ok = False
                if ok:
                    pending.discard(pid)

        while True:
            for pid in list(pending):
                if procs_by_pid[pid].poll() is not None:
                    pending.discard(pid)
                else:
                    with self._audio_lock:
                        if pid not in self._desired_audio:
                            pending.discard(pid)
            if pending:
                apply_once()
            remaining = sync_deadline - time.monotonic()
            if remaining <= 0:
                break
            time.sleep(min(0.02, remaining))

        if not pending:
            return

        def _finish_pending() -> None:
            deadline = time.monotonic() + 3.0
            while pending and time.monotonic() < deadline:
                for pid in list(pending):
                    proc = procs_by_pid.get(pid)
                    if proc is None or proc.poll() is not None:
                        pending.discard(pid)
                    else:
                        with self._audio_lock:
                            if pid not in self._desired_audio:
                                pending.discard(pid)
                if not pending:
                    return
                apply_once()
                if pending:
                    time.sleep(0.05)

        threading.Thread(target=_finish_pending, daemon=True).start()

    def get_running_pids(self) -> list[int]:
        res = subprocess.run(
            ["pgrep", "-f", ENGINE_PROC_PATTERN],
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode != 0:
            return []
        pids: list[int] = []
        for token in res.stdout.split():
            try:
                pids.append(int(token))
            except ValueError:
                continue
        return pids

    def _get_running_pids_by_monitor(self) -> dict[str, list[int]]:
        res = subprocess.run(
            ["pgrep", "-af", ENGINE_PROC_PATTERN],
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode != 0:
            return {}
        by_mon: dict[str, list[int]] = {}
        for line in res.stdout.splitlines():
            parts = line.split(None, 1)
            if len(parts) < 2:
                continue
            try:
                pid = int(parts[0])
            except ValueError:
                continue
            match = _SCREEN_ROOT_RE.search(parts[1])
            if match:
                by_mon.setdefault(match.group(1), []).append(pid)
        return by_mon

    def get_monitor_pids(self, monitor: str) -> list[int]:
        """Return running engine PIDs targeting a specific monitor."""
        return self._get_running_pids_by_monitor().get(monitor, [])

    def set_live_audio(
        self, silent: bool, volume: int, *, monitor: str | None = None
    ) -> bool:
        """Adjust volume/mute live via PipeWire/PulseAudio without restarting the wallpaper."""
        if not shutil.which("pactl"):
            return False

        if monitor is not None:
            target_pids = set(self.get_monitor_pids(monitor))
        elif self._audio_monitor:
            target_pids = set(self.get_monitor_pids(self._audio_monitor))
        else:
            running = self.get_running_pids()
            if silent or len(running) == 1:
                target_pids = set(running)
            else:
                return False

        if not target_pids:
            return False

        eff_silent = silent or volume <= 0
        launch_info = {pid: self._inspect_pid_audio(pid) for pid in target_pids}
        if not eff_silent and any(is_silent or base <= 0 for is_silent, base in launch_info.values()):
            return False
        if eff_silent and all(is_silent or base <= 0 for is_silent, base in launch_info.values()):
            with self._audio_lock:
                for pid in target_pids:
                    self._desired_audio[pid] = (True, 0)
            return True

        env = self._pactl_env()
        entries = self._fetch_pactl_entries(env)
        if entries is None:
            return False

        pid_sinks: dict[int, list[int]] = {}
        for sink_id, resolved_pid, _is_engine in entries:
            if resolved_pid in target_pids:
                pid_sinks.setdefault(resolved_pid, []).append(sink_id)

        if not pid_sinks:
            return False

        with self._audio_lock:
            for pid in target_pids:
                self._desired_audio[pid] = (eff_silent, 0 if eff_silent else volume)

        ok = False
        for pid, sink_ids in pid_sinks.items():
            _is_silent, base_vol = launch_info[pid]
            for sid in sink_ids:
                if self._apply_sink_input_audio(sid, eff_silent, volume, base_vol, env):
                    ok = True
        return ok

    def set_live_audio_routing(
        self,
        audio_monitor: str,
        volume_by_monitor: dict[str, int],
        *,
        silent_by_monitor: dict[str, bool] | None = None,
    ) -> bool:
        """Switch audio owner, mute state, and volumes across monitors without restarting."""
        if not shutil.which("pactl"):
            return False

        by_mon = self._get_running_pids_by_monitor()
        if not by_mon:
            return False

        plan: dict[int, tuple[bool, int, int]] = {}
        need_unmuted_pids: set[int] = set()
        for mon, pids in by_mon.items():
            vol = max(0, min(100, volume_by_monitor.get(mon, 0)))
            mon_silent = bool((silent_by_monitor or {}).get(mon, False))
            eff_silent = (mon != audio_monitor) or mon_silent or vol <= 0
            for pid in pids:
                launched_silent, base_vol = self._inspect_pid_audio(pid)
                if not eff_silent and (launched_silent or base_vol <= 0):
                    return False
                plan[pid] = (eff_silent, 0 if eff_silent else vol, base_vol)
                if not eff_silent:
                    need_unmuted_pids.add(pid)

        env = self._pactl_env()
        entries = self._fetch_pactl_entries(env)
        if entries is None:
            return False

        pid_sinks: dict[int, list[int]] = {}
        for sink_id, resolved_pid, _is_engine in entries:
            if resolved_pid in plan:
                pid_sinks.setdefault(resolved_pid, []).append(sink_id)

        # Require an actual stream for any monitor that needs audible output.
        if need_unmuted_pids and not any(pid in pid_sinks for pid in need_unmuted_pids):
            return False

        with self._audio_lock:
            self._audio_monitor = audio_monitor
            for pid, (eff_silent, vol, _base) in plan.items():
                self._desired_audio[pid] = (eff_silent, vol)

        for pid, (eff_silent, vol, base_vol) in plan.items():
            for sid in pid_sinks.get(pid, ()):
                if not self._apply_sink_input_audio(sid, eff_silent, vol, base_vol, env):
                    return False
        return True

    def send_live_settings(
        self,
        monitor: str,
        settings: WallpaperSettings,
        *,
        fields: set[str] | None = None,
    ) -> bool:
        """Send live runtime settings over the engine's per-PID Unix datagram socket."""
        payload = format_live_settings_message(settings, fields=fields)
        if not payload:
            return True

        pids = self.get_monitor_pids(monitor)
        if not pids:
            return False

        sent_any = False
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        try:
            for pid in pids:
                for path in get_control_socket_paths(pid):
                    if not path.exists():
                        continue
                    try:
                        sock.sendto(payload, str(path))
                        sent_any = True
                        break
                    except OSError:
                        continue
        finally:
            sock.close()
        return sent_any

    def build_command(
        self,
        wallpaper: Wallpaper,
        monitor: str,
        settings: WallpaperSettings | None = None,
    ) -> list[str]:
        return self.build_multi_command({monitor: wallpaper}, settings)

    def build_multi_command(
        self,
        assignments: dict[str, Wallpaper],
        settings: WallpaperSettings | None = None,
    ) -> list[str]:
        """Build a single linux-wallpaperengine command for one or more monitors."""
        binary = self.binary
        if binary is None:
            raise FileNotFoundError("linux-wallpaperengine binary not found")
        if not assignments:
            raise ValueError("At least one monitor assignment is required")

        cfg = settings or WallpaperSettings()
        cmd = [str(binary)]

        if _supports_layer_flag(binary):
            cmd.extend(["--layer", self._wayland_layer])

        if cfg.silent:
            cmd.append("--silent")
        else:
            cmd.extend(["--volume", str(max(0, min(100, cfg.volume)))])
            if cfg.no_automute:
                cmd.append("--noautomute")

        if cfg.fps > 0:
            cmd.extend(["--fps", str(cfg.fps)])

        if cfg.no_fullscreen_pause:
            cmd.append("--no-fullscreen-pause")

        if cfg.disable_mouse:
            cmd.append("--disable-mouse")

        if cfg.disable_parallax:
            cmd.append("--disable-parallax")

        if cfg.disable_particles:
            cmd.append("--disable-particles")

        if cfg.no_audio_processing:
            cmd.append("--no-audio-processing")

        for monitor, wallpaper in assignments.items():
            cmd.extend(["--screen-root", monitor, "--bg", str(wallpaper.path)])
            if cfg.scaling != "default":
                cmd.extend(["--scaling", cfg.scaling])
            if cfg.clamp in ("border", "repeat"):
                cmd.extend(["--clamp", cfg.clamp])

        for prop_key, prop_val in sorted(cfg.properties.items()):
            cmd.extend(["--set-property", f"{prop_key}={prop_val}"])

        return cmd

    def apply(
        self,
        wallpaper: Wallpaper,
        monitor: str,
        settings: WallpaperSettings | None = None,
    ) -> list[str]:
        """Stop any running engine instance and start the selected wallpaper."""
        return self.apply_all({monitor: wallpaper}, settings)

    def apply_all(
        self,
        assignments: dict[str, Wallpaper],
        settings: WallpaperSettings | None = None,
        *,
        settings_by_monitor: dict[str, WallpaperSettings] | None = None,
        audio_monitor: str | None = None,
    ) -> list[str]:
        """Apply wallpapers across monitors with isolated per-monitor audio control.

        Runs one engine process per active monitor so only `audio_monitor` plays sound
        (all other monitors are forced `--silent`) and each monitor respects its own
        per-wallpaper settings.
        """
        if not assignments:
            self.stop()
            return []

        base_cfg = settings or WallpaperSettings()
        self._paused = False
        old_pids = self.get_running_pids()
        new_procs: dict[str, subprocess.Popen[bytes]] = {}
        last_cmd: list[str] = []

        log_path = get_config_dir() / "engine.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)

        # Pick at most one monitor allowed to output audio when multiple monitors are active.
        allowed_audio_mon = audio_monitor
        if allowed_audio_mon is None and len(assignments) == 1:
            allowed_audio_mon = next(iter(assignments.keys()))

        has_pactl = shutil.which("pactl") is not None
        procs_by_pid: dict[int, subprocess.Popen[bytes]] = {}

        with log_path.open("w", encoding="utf-8") as log_file:
            for monitor, wallpaper in assignments.items():
                mon_cfg = (settings_by_monitor or {}).get(monitor, base_cfg)
                is_audio_owner = bool(allowed_audio_mon) and monitor == allowed_audio_mon
                effective_silent = mon_cfg.silent or not is_audio_owner or mon_cfg.volume <= 0
                launch_cfg = replace(
                    mon_cfg,
                    silent=False if has_pactl else effective_silent,
                    volume=LIVE_AUDIO_LAUNCH_VOLUME if has_pactl else mon_cfg.volume,
                    properties=dict(mon_cfg.properties),
                )
                cmd = self.build_command(wallpaper, monitor, launch_cfg)
                last_cmd = cmd
                proc = subprocess.Popen(
                    cmd,
                    stdout=subprocess.DEVNULL,
                    stderr=log_file,
                    start_new_session=True,
                )
                new_procs[monitor] = proc
                procs_by_pid[proc.pid] = proc
                with self._audio_lock:
                    self._desired_audio[proc.pid] = (
                        effective_silent,
                        0 if effective_silent else max(0, min(100, mon_cfg.volume)),
                    )
                if is_audio_owner:
                    if has_pactl:
                        self._launched_silent = False
                        self._launch_volume = LIVE_AUDIO_LAUNCH_VOLUME
                    else:
                        self._launched_silent = effective_silent
                        self._launch_volume = 0 if effective_silent else max(0, min(100, mon_cfg.volume))

        if has_pactl:
            self._launched_silent = False
            self._launch_volume = LIVE_AUDIO_LAUNCH_VOLUME
        elif not allowed_audio_mon:
            self._launched_silent = True
            self._launch_volume = 0

        handoff_delay = 0.45 if old_pids else 0.20
        sync_deadline = time.monotonic() + handoff_delay
        if has_pactl:
            self._apply_initial_live_audio(procs_by_pid, sync_deadline)
        else:
            time.sleep(handoff_delay)

        for monitor, proc in new_procs.items():
            rc = proc.poll()
            if rc is not None and rc != 0:
                detail = self._read_last_log_line(log_path)
                raise RuntimeError(detail or f"linux-wallpaperengine exited with code {rc}")

        with self._audio_lock:
            self._audio_monitor = allowed_audio_mon or ""
            self._monitor_pids = {mon: proc.pid for mon, proc in new_procs.items()}
            new_pid_set = set(self._monitor_pids.values())
            stale_pids = [pid for pid in old_pids if pid not in new_pid_set]
            for pid in stale_pids:
                self._desired_audio.pop(pid, None)
        if stale_pids:
            self._terminate_pids(stale_pids)

        return last_cmd

    def apply_monitor(
        self,
        monitor: str,
        wallpaper: Wallpaper,
        settings: WallpaperSettings,
        *,
        allow_audio: bool,
    ) -> list[str]:
        """Seamlessly swap the wallpaper on a single monitor without touching other displays."""
        has_pactl = shutil.which("pactl") is not None
        effective_silent = settings.silent or not allow_audio or settings.volume <= 0
        launch_cfg = replace(
            settings,
            silent=False if has_pactl else effective_silent,
            volume=LIVE_AUDIO_LAUNCH_VOLUME if has_pactl else settings.volume,
            properties=dict(settings.properties),
        )
        cmd = self.build_command(wallpaper, monitor, launch_cfg)
        old_pids = self.get_monitor_pids(monitor)

        log_path = get_config_dir() / "engine.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("w", encoding="utf-8") as log_file:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=log_file,
                start_new_session=True,
            )

        with self._audio_lock:
            self._desired_audio[proc.pid] = (
                effective_silent,
                0 if effective_silent else max(0, min(100, settings.volume)),
            )

        handoff_delay = 0.45 if old_pids else 0.20
        sync_deadline = time.monotonic() + handoff_delay
        if has_pactl:
            self._apply_initial_live_audio({proc.pid: proc}, sync_deadline)
        else:
            time.sleep(handoff_delay)

        rc = proc.poll()
        if rc is not None and rc != 0:
            detail = self._read_last_log_line(log_path)
            raise RuntimeError(detail or f"linux-wallpaperengine exited with code {rc}")

        with self._audio_lock:
            self._monitor_pids[monitor] = proc.pid
            if allow_audio:
                self._audio_monitor = monitor
                if has_pactl:
                    self._launched_silent = False
                    self._launch_volume = LIVE_AUDIO_LAUNCH_VOLUME
                else:
                    self._launched_silent = effective_silent
                    self._launch_volume = 0 if effective_silent else max(0, min(100, settings.volume))
            elif self._audio_monitor == monitor:
                self._audio_monitor = ""
            stale_pids = [pid for pid in old_pids if pid != proc.pid]
            for pid in stale_pids:
                self._desired_audio.pop(pid, None)

        if stale_pids:
            self._terminate_pids(stale_pids)

        return cmd

    def apply_span(
        self,
        assignments: dict[str, Wallpaper],
        settings: WallpaperSettings | None = None,
        *,
        allow_audio: bool = True,
    ) -> list[str]:
        """Apply spanned wallpapers using a single synchronized engine process."""
        if not assignments:
            self.stop()
            return []

        base_cfg = settings or WallpaperSettings()
        self._paused = False
        old_pids = self.get_running_pids()
        has_pactl = shutil.which("pactl") is not None
        effective_silent = base_cfg.silent or not allow_audio or base_cfg.volume <= 0
        launch_cfg = replace(
            base_cfg,
            silent=False if has_pactl else effective_silent,
            volume=LIVE_AUDIO_LAUNCH_VOLUME if has_pactl else base_cfg.volume,
            properties=dict(base_cfg.properties),
        )
        cmd = self.build_multi_command(assignments, launch_cfg)

        log_path = get_config_dir() / "engine.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("w", encoding="utf-8") as log_file:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=log_file,
                start_new_session=True,
            )

        with self._audio_lock:
            self._desired_audio[proc.pid] = (
                effective_silent,
                0 if effective_silent else max(0, min(100, base_cfg.volume)),
            )

        handoff_delay = 0.45 if old_pids else 0.20
        sync_deadline = time.monotonic() + handoff_delay
        if has_pactl:
            self._apply_initial_live_audio({proc.pid: proc}, sync_deadline)
        else:
            time.sleep(handoff_delay)

        rc = proc.poll()
        if rc is not None and rc != 0:
            detail = self._read_last_log_line(log_path)
            raise RuntimeError(detail or f"linux-wallpaperengine exited with code {rc}")

        with self._audio_lock:
            self._audio_monitor = next(iter(assignments.keys())) if allow_audio else ""
            self._monitor_pids = {mon: proc.pid for mon in assignments}
            if has_pactl:
                self._launched_silent = False
                self._launch_volume = LIVE_AUDIO_LAUNCH_VOLUME
            else:
                self._launched_silent = effective_silent
                self._launch_volume = 0 if effective_silent else max(0, min(100, base_cfg.volume))
            stale_pids = [pid for pid in old_pids if pid != proc.pid]
            for pid in stale_pids:
                self._desired_audio.pop(pid, None)

        if stale_pids:
            self._terminate_pids(stale_pids)

        return cmd

    def stop_monitor(self, monitor: str) -> None:
        """Stop only the engine process targeting a specific monitor."""
        pids = self.get_monitor_pids(monitor)
        with self._audio_lock:
            self._monitor_pids.pop(monitor, None)
            if self._audio_monitor == monitor:
                self._audio_monitor = ""
            for pid in pids:
                self._desired_audio.pop(pid, None)
        if pids:
            self._terminate_pids(pids)

    @staticmethod
    def _is_pid_stopped(pid: int) -> bool:
        """Return True if /proc/<pid>/stat reports stopped state ('T' or 't')."""
        try:
            stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="ignore")
            rparen = stat.rfind(")")
            if rparen == -1:
                return False
            fields = stat[rparen + 2 :].split()
            return bool(fields and fields[0] in ("T", "t"))
        except OSError:
            return False

    def is_paused(self) -> bool:
        """Return True if wallpapers are currently paused (in-process or SIGSTOP'd)."""
        if self._paused and self.is_running():
            return True
        pids = self.get_running_pids()
        if not pids:
            return False
        if all(self._is_pid_stopped(pid) for pid in pids):
            self._paused = True
            return True
        return False

    def pause_all(self) -> bool:
        """Freeze all running engine processes with SIGSTOP."""
        pids = self.get_running_pids()
        signaled = False
        for pid in pids:
            try:
                os.kill(pid, signal.SIGSTOP)
                signaled = True
            except OSError:
                continue
        if signaled:
            self._paused = True
        return signaled

    def resume_all(self) -> bool:
        """Resume all paused engine processes with SIGCONT."""
        pids = self.get_running_pids()
        signaled = False
        for pid in pids:
            try:
                os.kill(pid, signal.SIGCONT)
                signaled = True
            except OSError:
                continue
        if signaled or not pids:
            self._paused = False
        return signaled

    @staticmethod
    def _terminate_pids(pids: list[int]) -> None:
        for pid in pids:
            try:
                os.kill(pid, signal.SIGCONT)
            except OSError:
                pass
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass

        def _force_cleanup() -> None:
            time.sleep(1.0)
            for pid in pids:
                try:
                    os.kill(pid, 0)
                    os.kill(pid, signal.SIGKILL)
                except OSError:
                    pass

        threading.Thread(target=_force_cleanup, daemon=True).start()

    @staticmethod
    def _read_last_log_line(log_path: Path) -> str:
        try:
            lines = [ln.strip() for ln in log_path.read_text(encoding="utf-8", errors="ignore").splitlines() if ln.strip()]
            return lines[-1] if lines else ""
        except OSError:
            return ""

    def stop(self) -> None:
        """Stop all running linux-wallpaperengine instances and wait for exit."""
        self._paused = False
        with self._audio_lock:
            self._monitor_pids.clear()
            self._audio_monitor = ""
            self._desired_audio.clear()
        subprocess.run(
            ["pkill", "-CONT", "-f", ENGINE_PROC_PATTERN],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        subprocess.run(
            ["pkill", "-f", ENGINE_PROC_PATTERN],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        deadline = time.monotonic() + 1.5
        while time.monotonic() < deadline:
            if not self.is_running():
                return
            time.sleep(0.05)
        subprocess.run(
            ["pkill", "-9", "-f", ENGINE_PROC_PATTERN],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )

    def is_running(self) -> bool:
        res = subprocess.run(
            ["pgrep", "-f", ENGINE_PROC_PATTERN],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        return res.returncode == 0


def resolve_backend(
    preference: str = "auto",
    binary_path: str = "",
) -> str:
    """Resolve the active engine backend ('cli' or 'kde-plugin').

    In 'auto' mode on KDE Plasma:
    - Uses 'kde-plugin' when wallpaper-engine-kde-plugin is installed.
    - Falls back to 'cli' if the KDE plugin is missing but linux-wallpaperengine is available.
    - Defaults to 'kde-plugin' if neither is installed yet (so setup guides the user to the KDE plugin).
    On all other desktop environments, uses 'cli'.
    """
    from .kde_backend import find_kde_plugin, is_kde_plasma_session

    if preference == "cli":
        return "cli"
    if preference == "kde-plugin":
        return "kde-plugin"
    if is_kde_plasma_session():
        if find_kde_plugin() is not None:
            return "kde-plugin"
        if find_engine_binary(binary_path) is not None:
            return "cli"
        return "kde-plugin"
    return "cli"


def create_engine_controller(
    configured_binary: str = "",
    *,
    backend: str = "auto",
    wayland_layer: str = "background",
) -> WallpaperEngineController | object:
    """Create the appropriate backend controller for the current desktop session."""
    from .kde_backend import KdePlasmaController

    chosen = resolve_backend(backend, configured_binary)
    if chosen == "kde-plugin":
        return KdePlasmaController(wayland_layer=wayland_layer)
    return WallpaperEngineController(configured_binary, wayland_layer=wayland_layer)
