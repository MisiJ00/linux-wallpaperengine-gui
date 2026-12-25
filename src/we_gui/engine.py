"""Controller for linux-wallpaperengine binary and monitor detection."""

from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess
import threading
import time
from pathlib import Path

from .config import get_config_dir
from .models import Monitor, Wallpaper, WallpaperSettings

_ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;]*[a-zA-Z]")
# Linux /proc/<pid>/comm truncates process names to 15 chars, so `pkill -x linux-wallpaperengine`
# never matches. Match the full argv while excluding `linux-wallpaperengine-gui`.
ENGINE_PROC_PATTERN = r"(^|/)linux-wallpaperengine(\s|$)"
_SINK_INPUT_ID_RE = re.compile(r"^Sink Input #(\d+)")
_SINK_INPUT_PID_RE = re.compile(r'application\.process\.id\s*=\s*"(\d+)"')
_SINK_INPUT_BIN_RE = re.compile(r'application\.process\.binary\s*=\s*"([^"]+)"')

FALLBACK_BINARY_PATHS: tuple[Path, ...] = (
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
    """Detect connected displays across COSMIC, wlroots, X11, and DRM fallback."""
    monitors = _detect_via_cosmic_randr()
    if monitors:
        return monitors

    monitors = _detect_via_wlr_randr()
    if monitors:
        return monitors

    monitors = _detect_via_xrandr()
    if monitors:
        return monitors

    return _detect_via_drm()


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
    for raw_line in out.splitlines():
        line = _strip_ansi(raw_line)
        if line and not line[0].isspace():
            if "(disabled)" in line.lower():
                continue
            parts = line.split()
            if parts:
                name = parts[0]
                desc = " ".join(parts[1:]).strip("()")
                monitors.append(Monitor(name=name, description=desc, is_primary=len(monitors) == 0))
    return monitors


def _detect_via_wlr_randr() -> list[Monitor]:
    if not shutil.which("wlr-randr"):
        return []
    try:
        out = subprocess.check_output(["wlr-randr"], text=True, stderr=subprocess.DEVNULL)
    except Exception:
        return []

    monitors: list[Monitor] = []
    for line in out.splitlines():
        if line and not line[0].isspace():
            parts = line.split()
            if parts:
                name = parts[0]
                desc = " ".join(parts[1:]).strip('"')
                monitors.append(Monitor(name=name, description=desc, is_primary=len(monitors) == 0))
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
            monitors.append(Monitor(name=name, is_primary=is_primary))
    return monitors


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


def parse_pactl_sink_inputs(output: str, target_pids: set[int] | None = None) -> list[int]:
    """Return PulseAudio/PipeWire sink-input IDs belonging to linux-wallpaperengine."""
    matched: list[int] = []
    current_id: int | None = None
    current_pid: int | None = None
    current_bin: str = ""

    def flush() -> None:
        if current_id is None:
            return
        if target_pids and current_pid in target_pids:
            matched.append(current_id)
        elif current_bin in ("linux-wallpaperengine", "linux-wallpaper"):
            matched.append(current_id)

    for raw_line in output.splitlines():
        line = raw_line.strip()
        m_id = _SINK_INPUT_ID_RE.match(line)
        if m_id:
            flush()
            current_id = int(m_id.group(1))
            current_pid = None
            current_bin = ""
            continue
        if current_id is None:
            continue
        m_pid = _SINK_INPUT_PID_RE.search(line)
        if m_pid:
            current_pid = int(m_pid.group(1))
        m_bin = _SINK_INPUT_BIN_RE.search(line)
        if m_bin:
            current_bin = m_bin.group(1)

    flush()
    return matched


class WallpaperEngineController:
    """Manages launching, seamlessly switching, and controlling linux-wallpaperengine."""

    def __init__(self, configured_binary: str = "") -> None:
        self._configured_binary = configured_binary
        self._launch_volume: int = 0
        self._launched_silent: bool = True
        self._monitor_pids: dict[str, int] = {}

    @property
    def binary(self) -> Path | None:
        return find_engine_binary(self._configured_binary)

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

    def get_monitor_pids(self, monitor: str) -> list[int]:
        """Return running engine PIDs targeting a specific monitor."""
        res = subprocess.run(
            ["pgrep", "-af", ENGINE_PROC_PATTERN],
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode != 0:
            return []
        pids: list[int] = []
        token_pair = f"--screen-root {monitor}"
        for line in res.stdout.splitlines():
            parts = line.split(None, 1)
            if len(parts) < 2:
                continue
            try:
                pid = int(parts[0])
            except ValueError:
                continue
            if token_pair in parts[1]:
                pids.append(pid)
        return pids

    def set_live_audio(self, silent: bool, volume: int) -> bool:
        """Adjust volume/mute live via PipeWire/PulseAudio without restarting the wallpaper."""
        if not shutil.which("pactl"):
            return False

        pids = set(self.get_running_pids())
        if not pids:
            return False

        env = dict(os.environ)
        env["LC_ALL"] = "C"
        try:
            out = subprocess.check_output(
                ["pactl", "list", "sink-inputs"],
                text=True,
                stderr=subprocess.DEVNULL,
                env=env,
            )
        except Exception:
            return False

        sink_ids = parse_pactl_sink_inputs(out, pids)
        if not sink_ids:
            return False

        base = self._launch_volume if self._launch_volume > 0 else 100
        vol_pct = 0 if silent else max(0, min(200, round(max(0, min(100, volume)) * 100 / base)))
        mute_arg = "1" if silent else "0"

        for sid in sink_ids:
            subprocess.run(
                ["pactl", "set-sink-input-mute", str(sid), mute_arg],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=env,
                check=False,
            )
            if not silent:
                subprocess.run(
                    ["pactl", "set-sink-input-volume", str(sid), f"{vol_pct}%"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    env=env,
                    check=False,
                )
        return True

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

        for monitor, wallpaper in assignments.items():
            cmd.extend(["--screen-root", monitor, "--bg", str(wallpaper.path)])
            if cfg.scaling != "default":
                cmd.extend(["--scaling", cfg.scaling])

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
        old_pids = self.get_running_pids()
        new_procs: dict[str, subprocess.Popen[bytes]] = {}
        last_cmd: list[str] = []

        log_path = get_config_dir() / "engine.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)

        # Pick at most one monitor allowed to output audio when multiple monitors are active.
        allowed_audio_mon = audio_monitor
        if allowed_audio_mon is None and len(assignments) == 1:
            allowed_audio_mon = next(iter(assignments.keys()))

        with log_path.open("w", encoding="utf-8") as log_file:
            for monitor, wallpaper in assignments.items():
                mon_cfg = (settings_by_monitor or {}).get(monitor, base_cfg)
                is_audio_owner = bool(allowed_audio_mon) and monitor == allowed_audio_mon
                effective_silent = mon_cfg.silent or not is_audio_owner
                effective_cfg = WallpaperSettings(
                    silent=effective_silent,
                    volume=mon_cfg.volume,
                    fps=mon_cfg.fps,
                    no_fullscreen_pause=mon_cfg.no_fullscreen_pause,
                    no_automute=mon_cfg.no_automute,
                    scaling=mon_cfg.scaling,
                )
                cmd = self.build_command(wallpaper, monitor, effective_cfg)
                last_cmd = cmd
                proc = subprocess.Popen(
                    cmd,
                    stdout=subprocess.DEVNULL,
                    stderr=log_file,
                    start_new_session=True,
                )
                new_procs[monitor] = proc
                if is_audio_owner:
                    self._launched_silent = effective_silent
                    self._launch_volume = 0 if effective_silent else max(0, min(100, mon_cfg.volume))

        if not allowed_audio_mon:
            self._launched_silent = True
            self._launch_volume = 0

        handoff_delay = 0.45 if old_pids else 0.20
        time.sleep(handoff_delay)

        for monitor, proc in new_procs.items():
            rc = proc.poll()
            if rc is not None and rc != 0:
                detail = self._read_last_log_line(log_path)
                raise RuntimeError(detail or f"linux-wallpaperengine exited with code {rc}")

        self._monitor_pids = {mon: proc.pid for mon, proc in new_procs.items()}
        new_pid_set = set(self._monitor_pids.values())
        stale_pids = [pid for pid in old_pids if pid not in new_pid_set]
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
        effective_silent = settings.silent or not allow_audio
        effective_cfg = WallpaperSettings(
            silent=effective_silent,
            volume=settings.volume,
            fps=settings.fps,
            no_fullscreen_pause=settings.no_fullscreen_pause,
            no_automute=settings.no_automute,
            scaling=settings.scaling,
        )
        cmd = self.build_command(wallpaper, monitor, effective_cfg)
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

        handoff_delay = 0.45 if old_pids else 0.20
        time.sleep(handoff_delay)
        rc = proc.poll()
        if rc is not None and rc != 0:
            detail = self._read_last_log_line(log_path)
            raise RuntimeError(detail or f"linux-wallpaperengine exited with code {rc}")

        self._monitor_pids[monitor] = proc.pid
        if allow_audio:
            self._launched_silent = effective_silent
            self._launch_volume = 0 if effective_silent else max(0, min(100, settings.volume))

        stale_pids = [pid for pid in old_pids if pid != proc.pid]
        if stale_pids:
            self._terminate_pids(stale_pids)

        return cmd

    def stop_monitor(self, monitor: str) -> None:
        """Stop only the engine process targeting a specific monitor."""
        pids = self.get_monitor_pids(monitor)
        self._monitor_pids.pop(monitor, None)
        if pids:
            self._terminate_pids(pids)

    @staticmethod
    def _terminate_pids(pids: list[int]) -> None:
        for pid in pids:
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
