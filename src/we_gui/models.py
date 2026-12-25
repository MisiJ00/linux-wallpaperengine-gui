"""Core data models for wallpapers, monitors, and application state."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

WallpaperType = Literal["scene", "video", "web", "application", "unknown"]


@dataclass(frozen=True)
class Wallpaper:
    """Represents a single Steam Workshop wallpaper entry."""

    id: str
    title: str
    wallpaper_type: WallpaperType
    path: Path
    preview_path: Path | None = None
    description: str = ""
    tags: tuple[str, ...] = ()
    content_rating: str = ""

    @property
    def display_type(self) -> str:
        mapping = {
            "scene": "Scene",
            "video": "Video",
            "web": "Web",
            "application": "App",
            "unknown": "Other",
        }
        return mapping.get(self.wallpaper_type, "Other")

    def matches_query(self, query: str) -> bool:
        if not query:
            return True
        q = query.lower().strip()
        if q in self.title.lower() or q in self.id.lower():
            return True
        return any(q in tag.lower() for tag in self.tags)


@dataclass(frozen=True)
class Monitor:
    """Represents a connected display output."""

    name: str
    description: str = ""
    is_primary: bool = False


@dataclass
class WallpaperSettings:
    """Per-wallpaper or global playback settings (extensible for future milestones)."""

    silent: bool = True
    volume: int = 50
    fps: int = 30
    no_fullscreen_pause: bool = False


@dataclass
class AppConfig:
    """Persisted user configuration."""

    binary_path: str = ""
    custom_workshop_dirs: list[str] = field(default_factory=list)
    active_wallpapers: dict[str, str] = field(default_factory=dict)  # monitor -> wallpaper_id
    default_settings: WallpaperSettings = field(default_factory=WallpaperSettings)
    autostart_enabled: bool = False
