"""Controller for linux-wallpaperengine binary and monitor detection."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from .models import Monitor, Wallpaper, WallpaperSettings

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


def _detect_via_cosmic_randr() -> list[Monitor]:
    if not shutil.which("cosmic-randr"):
        return []
    try:
        out = subprocess.check_output(["cosmic-randr", "list"], text=True, stderr=subprocess.DEVNULL)
    except Exception:
        return []

    monitors: list[Monitor] = []
    for line in out.splitlines():
        if line and not line[0].isspace():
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


class WallpaperEngineController:
    """Manages launching and stopping linux-wallpaperengine processes."""

    def __init__(self, configured_binary: str = "") -> None:
        self._configured_binary = configured_binary

    @property
    def binary(self) -> Path | None:
        return find_engine_binary(self._configured_binary)

    def build_command(
        self,
        wallpaper: Wallpaper,
        monitor: str,
        settings: WallpaperSettings | None = None,
    ) -> list[str]:
        binary = self.binary
        if binary is None:
            raise FileNotFoundError("linux-wallpaperengine binary not found.")

        cfg = settings or WallpaperSettings()
        cmd = [str(binary), "--screen-root", monitor]

        if cfg.silent:
            cmd.append("--silent")
        else:
            cmd.extend(["--volume", str(max(0, min(100, cfg.volume)))])

        if cfg.fps > 0:
            cmd.extend(["--fps", str(cfg.fps)])

        if cfg.no_fullscreen_pause:
            cmd.append("--no-fullscreen-pause")

        cmd.append(str(wallpaper.path))
        return cmd

    def apply(
        self,
        wallpaper: Wallpaper,
        monitor: str,
        settings: WallpaperSettings | None = None,
    ) -> list[str]:
        """Stop any running engine instance and start the selected wallpaper."""
        cmd = self.build_command(wallpaper, monitor, settings)
        self.stop()
        subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return cmd

    def stop(self) -> None:
        """Stop all running linux-wallpaperengine instances."""
        subprocess.run(
            ["pkill", "-x", "linux-wallpaperengine"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )

    def is_running(self) -> bool:
        res = subprocess.run(
            ["pgrep", "-x", "linux-wallpaperengine"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        return res.returncode == 0
