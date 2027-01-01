"""Core data models for wallpapers, monitors, and application state."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

WallpaperType = Literal["scene", "video", "web", "application", "unknown"]
ScalingMode = Literal["default", "fill", "fit", "stretch"]
ClampMode = Literal["clamp", "border", "repeat"]
WaylandLayer = Literal["background", "bottom"]
EngineBackend = Literal["auto", "cli", "kde-plugin"]
SortMode = Literal["title_asc", "title_desc", "newest", "favorites"]
PlaylistOrder = Literal["sequential", "random"]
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
    mtime: float = 0.0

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
    x: int = 0
    y: int = 0
    width: int = 0
    height: int = 0


@dataclass
class WallpaperSettings:
    """Per-wallpaper or global playback settings."""

    silent: bool = True
    volume: int = 50
    fps: int = 30
    no_fullscreen_pause: bool = False
    no_automute: bool = True
    scaling: ScalingMode = "default"
    clamp: ClampMode = "clamp"
    disable_mouse: bool = False
    disable_parallax: bool = False
    disable_particles: bool = False
    no_audio_processing: bool = False
    properties: dict[str, str] = field(default_factory=dict)


@dataclass
class Playlist:
    """Named wallpaper rotation playlist."""

    name: str
    wallpaper_ids: list[str] = field(default_factory=list)
    interval_minutes: int = 15
    order: PlaylistOrder = "sequential"


@dataclass
class Profile:
    """Named multi-monitor wallpaper preset."""

    name: str
    wallpapers: dict[str, str] = field(default_factory=dict)  # monitor -> wallpaper_id
    audio_monitor: str = ""
    active_playlists: dict[str, str] = field(default_factory=dict)  # monitor -> playlist name
    span_mode: bool = False
    span_wallpaper_id: str = ""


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
    favorites: list[str] = field(default_factory=list)
    sort_mode: SortMode = "title_asc"
    playlists: list[Playlist] = field(default_factory=list)
    active_playlists: dict[str, str] = field(default_factory=dict)  # monitor -> playlist name
    minimize_to_tray: bool = False
    profiles: list[Profile] = field(default_factory=list)
    active_profile: str = ""
    span_mode: bool = False
    span_wallpaper_id: str = ""
    pause_on_battery: bool = False
    pause_on_power_saver: bool = False
    pause_on_gamemode: bool = False
    pause_apps: list[str] = field(default_factory=list)
    last_selected_monitor: str = ""
    wayland_layer: WaylandLayer = "background"
    backend: EngineBackend = "auto"

    def effective_settings(self, wallpaper_id: str | None = None) -> WallpaperSettings:
        if wallpaper_id and wallpaper_id in self.wallpaper_settings:
            return self.wallpaper_settings[wallpaper_id]
        return self.default_settings
