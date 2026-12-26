"""Configuration loading and saving in XDG config directory."""

from __future__ import annotations

import json
import os
from dataclasses import asdict
from pathlib import Path

from .models import AppConfig, Playlist, WallpaperSettings


def get_config_dir() -> Path:
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg else Path.home() / ".config"
    return base / "linux-wallpaperengine-gui"


def get_config_path() -> Path:
    return get_config_dir() / "config.json"


def _parse_settings(raw: dict[str, object]) -> WallpaperSettings:
    scaling = str(raw.get("scaling", "default"))
    if scaling not in ("default", "fill", "fit", "stretch"):
        scaling = "default"
    clamp = str(raw.get("clamp", "clamp"))
    if clamp not in ("clamp", "border", "repeat"):
        clamp = "clamp"
    props_raw = raw.get("properties", {})
    props: dict[str, str] = {}
    if isinstance(props_raw, dict):
        for k, v in props_raw.items():
            props[str(k)] = str(v)
    return WallpaperSettings(
        silent=bool(raw.get("silent", True)),
        volume=max(0, min(100, int(raw.get("volume", 50)))),
        fps=max(1, int(raw.get("fps", 30))),
        no_fullscreen_pause=bool(raw.get("no_fullscreen_pause", False)),
        no_automute=bool(raw.get("no_automute", True)),
        scaling=scaling,  # type: ignore[arg-type]
        clamp=clamp,  # type: ignore[arg-type]
        disable_mouse=bool(raw.get("disable_mouse", False)),
        disable_parallax=bool(raw.get("disable_parallax", False)),
        disable_particles=bool(raw.get("disable_particles", False)),
        no_audio_processing=bool(raw.get("no_audio_processing", False)),
        properties=props,
    )


def _parse_playlists(raw: object) -> list[Playlist]:
    if not isinstance(raw, list):
        return []
    playlists: list[Playlist] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name", "")).strip()
        if not name:
            continue
        order = str(item.get("order", "sequential"))
        if order not in ("sequential", "random"):
            order = "sequential"
        try:
            interval = max(1, int(item.get("interval_minutes", 15)))
        except (TypeError, ValueError):
            interval = 15
        wp_ids_raw = item.get("wallpaper_ids", [])
        wp_ids = [str(w) for w in wp_ids_raw] if isinstance(wp_ids_raw, list) else []
        playlists.append(
            Playlist(
                name=name,
                wallpaper_ids=wp_ids,
                interval_minutes=interval,
                order=order,  # type: ignore[arg-type]
            )
        )
    return playlists


def load_config() -> AppConfig:
    path = get_config_path()
    if not path.is_file():
        return AppConfig()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        settings = _parse_settings(raw.get("default_settings", {}))
        per_wp_raw = raw.get("wallpaper_settings", {})
        per_wp: dict[str, WallpaperSettings] = {}
        if isinstance(per_wp_raw, dict):
            for wid, sraw in per_wp_raw.items():
                if isinstance(sraw, dict):
                    per_wp[str(wid)] = _parse_settings(sraw)
        sort_mode = str(raw.get("sort_mode", "title_asc"))
        if sort_mode not in ("title_asc", "title_desc", "newest", "favorites"):
            sort_mode = "title_asc"
        favorites_raw = raw.get("favorites", [])
        favorites = [str(f) for f in favorites_raw] if isinstance(favorites_raw, list) else []
        active_pl_raw = raw.get("active_playlists", {})
        active_pl = (
            {str(k): str(v) for k, v in active_pl_raw.items() if k and v}
            if isinstance(active_pl_raw, dict)
            else {}
        )
        return AppConfig(
            binary_path=str(raw.get("binary_path", "")),
            custom_workshop_dirs=list(raw.get("custom_workshop_dirs", [])),
            active_wallpapers=dict(raw.get("active_wallpapers", {})),
            audio_monitor=str(raw.get("audio_monitor", "")),
            default_settings=settings,
            wallpaper_settings=per_wp,
            autostart_enabled=bool(raw.get("autostart_enabled", False)),
            favorites=favorites,
            sort_mode=sort_mode,  # type: ignore[arg-type]
            playlists=_parse_playlists(raw.get("playlists", [])),
            active_playlists=active_pl,
            minimize_to_tray=bool(raw.get("minimize_to_tray", False)),
        )
    except Exception:
        return AppConfig()


def save_config(config: AppConfig) -> None:
    path = get_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(asdict(config), indent=2), encoding="utf-8")
