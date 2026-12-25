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


def load_config() -> AppConfig:
    path = get_config_path()
    if not path.is_file():
        return AppConfig()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        settings_raw = raw.get("default_settings", {})
        settings = WallpaperSettings(
            silent=bool(settings_raw.get("silent", True)),
            volume=int(settings_raw.get("volume", 50)),
            fps=int(settings_raw.get("fps", 30)),
            no_fullscreen_pause=bool(settings_raw.get("no_fullscreen_pause", False)),
        )
        return AppConfig(
            binary_path=str(raw.get("binary_path", "")),
            custom_workshop_dirs=list(raw.get("custom_workshop_dirs", [])),
            active_wallpapers=dict(raw.get("active_wallpapers", {})),
            default_settings=settings,
            autostart_enabled=bool(raw.get("autostart_enabled", False)),
        )
    except Exception:
        return AppConfig()


def save_config(config: AppConfig) -> None:
    path = get_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(asdict(config), indent=2), encoding="utf-8")
