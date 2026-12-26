"""Core data models for wallpapers, monitors, and application state."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

WallpaperType = Literal["scene", "video", "web", "application", "unknown"]
ScalingMode = Literal["default", "fill", "fit", "stretch"]
PropertyType = Literal["bool", "slider", "combo", "color", "text"]


@dataclass(frozen=True)
class WallpaperProperty:
    """Interactive wallpaper property declared in project.json."""

    key: str
    label: str
    prop_type: PropertyType
    default: str
    order: int = 0
    min_val: float = 0.0
    max_val: float = 100.0
    step: float = 1.0
    options: tuple[tuple[str, str], ...] = ()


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
    """Per-wallpaper or global playback settings."""

    silent: bool = True
    volume: int = 50
    fps: int = 30
    no_fullscreen_pause: bool = False
    no_automute: bool = True
    scaling: ScalingMode = "default"
    properties: dict[str, str] = field(default_factory=dict)


@dataclass
class AppConfig:
    """Persisted user configuration."""

    binary_path: str = ""
    custom_workshop_dirs: list[str] = field(default_factory=list)
    active_wallpapers: dict[str, str] = field(default_factory=dict)  # monitor -> wallpaper_id
    audio_monitor: str = ""  # monitor name allowed to play audio, or "" for muted/off
    default_settings: WallpaperSettings = field(default_factory=WallpaperSettings)
    wallpaper_settings: dict[str, WallpaperSettings] = field(default_factory=dict)  # wallpaper_id -> overrides
    autostart_enabled: bool = False

    def effective_settings(self, wallpaper_id: str | None = None) -> WallpaperSettings:
        if wallpaper_id and wallpaper_id in self.wallpaper_settings:
            return self.wallpaper_settings[wallpaper_id]
        return self.default_settings
