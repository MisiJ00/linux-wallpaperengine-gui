"""Steam Workshop discovery helpers and live filesystem directory watcher."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
import shutil

import gi

gi.require_version("Gio", "2.0")
gi.require_version("GLib", "2.0")

from gi.repository import Gio, GLib  # noqa: E402

from .scanner import DEFAULT_STEAM_ROOTS, WORKSHOP_APP_ID  # noqa: E402

_RELEVANT_EVENTS = (
    Gio.FileMonitorEvent.CREATED,
    Gio.FileMonitorEvent.DELETED,
    Gio.FileMonitorEvent.CHANGES_DONE_HINT,
    Gio.FileMonitorEvent.MOVED_IN,
    Gio.FileMonitorEvent.MOVED_OUT,
)


def build_workshop_urls(wallpaper_id: str | None = None) -> tuple[str, str]:
    """Return (steam_uri, https_url) for browsing Workshop or viewing a single item."""
    if wallpaper_id and wallpaper_id.strip():
        wid = wallpaper_id.strip()
        return (
            f"steam://url/CommunityFilePage/{wid}",
            f"https://steamcommunity.com/sharedfiles/filedetails/?id={wid}",
        )
    return (
        f"steam://url/SteamWorkshopPage/{WORKSHOP_APP_ID}",
        f"https://steamcommunity.com/app/{WORKSHOP_APP_ID}/workshop/",
    )


def has_steam_installed() -> bool:
    """Return True if Steam appears to be installed locally."""
    if shutil.which("steam"):
        return True
    return any(root.is_dir() for root in DEFAULT_STEAM_ROOTS)


def open_steam_workshop(wallpaper_id: str | None = None) -> bool:
    """Open Steam Workshop in the Steam client when available, falling back to HTTPS."""
    steam_uri, https_url = build_workshop_urls(wallpaper_id)
    candidates = (steam_uri, https_url) if has_steam_installed() else (https_url,)
    for uri in candidates:
        try:
            if Gio.AppInfo.launch_default_for_uri(uri, None):
                return True
        except Exception:
            continue
    return False


class WorkshopWatcher:
    """Monitors Steam Workshop folders for added/removed wallpapers with debounce."""

    def __init__(
        self,
        on_change: Callable[[], None],
        *,
        debounce_ms: int = 800,
    ) -> None:
        self._on_change = on_change
        self._debounce_ms = debounce_ms
        self._monitors: list[Gio.FileMonitor] = []
        self._watched_dirs: tuple[Path, ...] = ()
        self._debounce_id: int = 0

    def start(self, dirs: list[Path]) -> None:
        """Start (or update) directory monitors for the given Workshop directories."""
        normalized: list[Path] = []
        seen: set[Path] = set()
        for d in dirs:
            try:
                resolved = d.resolve()
            except OSError:
                continue
            if resolved.is_dir() and resolved not in seen:
                seen.add(resolved)
                normalized.append(resolved)

        target = tuple(normalized)
        if target == self._watched_dirs and self._monitors:
            return

        self.stop()
        self._watched_dirs = target
        for directory in target:
            try:
                gfile = Gio.File.new_for_path(str(directory))
                monitor = gfile.monitor_directory(Gio.FileMonitorFlags.NONE, None)
                monitor.connect("changed", self._on_file_event)
                self._monitors.append(monitor)
            except Exception:
                continue

    def stop(self) -> None:
        """Cancel all active directory monitors and pending debounce timers."""
        if self._debounce_id:
            GLib.source_remove(self._debounce_id)
            self._debounce_id = 0
        for monitor in self._monitors:
            try:
                monitor.cancel()
            except Exception:
                pass
        self._monitors.clear()
        self._watched_dirs = ()

    def _on_file_event(
        self,
        _monitor: Gio.FileMonitor,
        _file: Gio.File,
        _other_file: Gio.File | None,
        event_type: Gio.FileMonitorEvent,
    ) -> None:
        if event_type not in _RELEVANT_EVENTS:
            return
        self._schedule_notify()

    def _schedule_notify(self) -> None:
        if self._debounce_id:
            GLib.source_remove(self._debounce_id)
        self._debounce_id = GLib.timeout_add(self._debounce_ms, self._fire_change)

    def _fire_change(self) -> bool:
        self._debounce_id = 0
        self._on_change()
        return False
