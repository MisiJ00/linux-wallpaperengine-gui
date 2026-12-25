"""Scans Steam Workshop directories for Wallpaper Engine items."""

from __future__ import annotations

import json
from pathlib import Path

from .models import Wallpaper, WallpaperType

WORKSHOP_APP_ID = "431960"

DEFAULT_STEAM_WORKSHOP_DIRS: tuple[Path, ...] = (
    Path.home() / ".local/share/Steam/steamapps/workshop/content" / WORKSHOP_APP_ID,
    Path.home() / ".steam/steam/steamapps/workshop/content" / WORKSHOP_APP_ID,
    Path.home()
    / ".var/app/com.valvesoftware.Steam/.local/share/Steam/steamapps/workshop/content"
    / WORKSHOP_APP_ID,
)

PREVIEW_CANDIDATES = (
    "preview.jpg",
    "preview.jpeg",
    "preview.png",
    "preview.gif",
    "preview.webp",
)


def _normalize_type(raw_type: str | None) -> WallpaperType:
    if not raw_type:
        return "unknown"
    t = raw_type.strip().lower()
    if t in ("scene", "video", "web", "application"):
        return t  # type: ignore[return-value]
    return "unknown"


def _resolve_preview(folder: Path, declared_preview: str | None) -> Path | None:
    if declared_preview:
        candidate = folder / declared_preview
        if candidate.is_file():
            return candidate
    for name in PREVIEW_CANDIDATES:
        candidate = folder / name
        if candidate.is_file():
            return candidate
    return None


def parse_wallpaper_folder(folder: Path) -> Wallpaper | None:
    """Parse a single Steam Workshop wallpaper directory into a Wallpaper object."""
    if not folder.is_dir():
        return None

    project_file = folder / "project.json"
    if not project_file.is_file():
        return None

    try:
        data = json.loads(project_file.read_text(encoding="utf-8", errors="ignore"))
    except Exception:
        return None

    if not isinstance(data, dict):
        return None

    title = str(data.get("title") or folder.name).strip()
    wtype = _normalize_type(data.get("type"))
    preview = _resolve_preview(folder, data.get("preview"))
    description = str(data.get("description") or "").strip()
    raw_tags = data.get("tags")
    tags = tuple(str(t) for t in raw_tags) if isinstance(raw_tags, list) else ()
    content_rating = str(data.get("contentrating") or "").strip()

    return Wallpaper(
        id=folder.name,
        title=title,
        wallpaper_type=wtype,
        path=folder,
        preview_path=preview,
        description=description,
        tags=tags,
        content_rating=content_rating,
    )


def get_workshop_dirs(custom_dirs: list[str] | None = None) -> list[Path]:
    """Return deduplicated existing Steam Workshop directories."""
    seen: set[Path] = set()
    result: list[Path] = []

    candidates: list[Path] = list(DEFAULT_STEAM_WORKSHOP_DIRS)
    if custom_dirs:
        candidates.extend(Path(d).expanduser() for d in custom_dirs if d)

    for path in candidates:
        try:
            resolved = path.resolve()
        except OSError:
            continue
        if resolved.is_dir() and resolved not in seen:
            seen.add(resolved)
            result.append(resolved)

    return result


def scan_wallpapers(custom_dirs: list[str] | None = None) -> list[Wallpaper]:
    """Scan all available Steam Workshop directories and return sorted wallpapers."""
    wallpapers_by_id: dict[str, Wallpaper] = {}

    for base_dir in get_workshop_dirs(custom_dirs):
        try:
            entries = list(base_dir.iterdir())
        except OSError:
            continue
        for entry in entries:
            wp = parse_wallpaper_folder(entry)
            if wp is not None and wp.id not in wallpapers_by_id:
                wallpapers_by_id[wp.id] = wp

    return sorted(wallpapers_by_id.values(), key=lambda w: w.title.lower())
