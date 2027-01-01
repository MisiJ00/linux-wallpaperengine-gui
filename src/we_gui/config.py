"""Configuration loading and saving in XDG config directory."""

from __future__ import annotations

import json
import os
from dataclasses import asdict
from pathlib import Path

from .models import AppConfig, Playlist, Profile, WallpaperSettings


def get_config_dir() -> Path:
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg else Path.home() / ".config"
    return base / "linux-wallpaperengine-gui"


def get_config_path() -> Path:
    return get_config_dir() / "config.json"


def _safe_int(value: object, default: int) -> int:
    if isinstance(value, bool):
        return default
    try:
        return int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default


def _parse_str_dict(raw: object) -> dict[str, str]:
    if not isinstance(raw, dict):
        return {}
    return {str(k): str(v) for k, v in raw.items() if k and v is not None}


def _parse_pause_apps(raw: object) -> list[str]:
    if not isinstance(raw, list):
        return []
    result: list[str] = []
    seen: set[str] = set()
    for item in raw:
        name = str(item).strip()
        if not name:
            continue
        key = name.lower()
        if key not in seen:
            seen.add(key)
            result.append(name)
    return result


def _parse_settings(raw: object) -> WallpaperSettings:
    if not isinstance(raw, dict):
        return WallpaperSettings()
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
        volume=max(0, min(100, _safe_int(raw.get("volume", 50), 50))),
        fps=max(1, _safe_int(raw.get("fps", 30), 30)),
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
        interval = max(1, _safe_int(item.get("interval_minutes", 15), 15))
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


def _parse_profiles(raw: object) -> list[Profile]:
    if not isinstance(raw, list):
        return []
    profiles: list[Profile] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name", "")).strip()
        if not name:
            continue
        profiles.append(
            Profile(
                name=name,
                wallpapers=_parse_str_dict(item.get("wallpapers", {})),
                audio_monitor=str(item.get("audio_monitor", "") or ""),
                active_playlists=_parse_str_dict(item.get("active_playlists", {})),
                span_mode=bool(item.get("span_mode", False)),
                span_wallpaper_id=str(item.get("span_wallpaper_id", "") or ""),
            )
        )
    return profiles


def load_config() -> AppConfig:
    path = get_config_path()
    if not path.is_file():
        return AppConfig()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return AppConfig()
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
        wayland_layer = str(raw.get("wayland_layer", "background"))
        if wayland_layer not in ("background", "bottom"):
            wayland_layer = "background"
        backend = str(raw.get("backend", "auto"))
        if backend not in ("auto", "cli", "kde-plugin"):
            backend = "auto"
        favorites_raw = raw.get("favorites", [])
        favorites = [str(f) for f in favorites_raw if f] if isinstance(favorites_raw, list) else []
        custom_dirs_raw = raw.get("custom_workshop_dirs", [])
        custom_dirs = [str(d) for d in custom_dirs_raw if d] if isinstance(custom_dirs_raw, list) else []
        return AppConfig(
            binary_path=str(raw.get("binary_path", "") or ""),
            custom_workshop_dirs=custom_dirs,
            active_wallpapers=_parse_str_dict(raw.get("active_wallpapers", {})),
            audio_monitor=str(raw.get("audio_monitor", "") or ""),
            default_settings=settings,
            wallpaper_settings=per_wp,
            autostart_enabled=bool(raw.get("autostart_enabled", False)),
            favorites=favorites,
            sort_mode=sort_mode,  # type: ignore[arg-type]
            playlists=_parse_playlists(raw.get("playlists", [])),
            active_playlists=_parse_str_dict(raw.get("active_playlists", {})),
            minimize_to_tray=bool(raw.get("minimize_to_tray", False)),
            profiles=_parse_profiles(raw.get("profiles", [])),
            active_profile=str(raw.get("active_profile", "") or ""),
            span_mode=bool(raw.get("span_mode", False)),
            span_wallpaper_id=str(raw.get("span_wallpaper_id", "") or ""),
            pause_on_battery=bool(raw.get("pause_on_battery", False)),
            pause_on_power_saver=bool(raw.get("pause_on_power_saver", False)),
            pause_on_gamemode=bool(raw.get("pause_on_gamemode", False)),
            pause_apps=_parse_pause_apps(raw.get("pause_apps", [])),
            last_selected_monitor=str(raw.get("last_selected_monitor", "") or ""),
            wayland_layer=wayland_layer,  # type: ignore[arg-type]
            backend=backend,  # type: ignore[arg-type]
        )
    except Exception:
        return AppConfig()


def save_config(config: AppConfig) -> None:
    path = get_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(".json.tmp")
    payload = json.dumps(asdict(config), indent=2)
    with tmp_path.open("w", encoding="utf-8") as fh:
        fh.write(payload)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp_path, path)
