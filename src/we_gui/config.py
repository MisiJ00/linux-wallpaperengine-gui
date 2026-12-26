"""Configuration loading and saving in XDG config directory."""

from __future__ import annotations

import json
import os
from dataclasses import asdict
from pathlib import Path

from .models import AppConfig, WallpaperSettings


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
        properties=props,
    )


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
        return AppConfig(
            binary_path=str(raw.get("binary_path", "")),
            custom_workshop_dirs=list(raw.get("custom_workshop_dirs", [])),
            active_wallpapers=dict(raw.get("active_wallpapers", {})),
            audio_monitor=str(raw.get("audio_monitor", "")),
            default_settings=settings,
            wallpaper_settings=per_wp,
            autostart_enabled=bool(raw.get("autostart_enabled", False)),
        )
    except Exception:
        return AppConfig()


def save_config(config: AppConfig) -> None:
    path = get_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(asdict(config), indent=2), encoding="utf-8")
