"""Scans Steam Workshop directories for Wallpaper Engine items."""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

from .models import PropertyType, Wallpaper, WallpaperProperty, WallpaperType

WORKSHOP_APP_ID = "431960"

DEFAULT_STEAM_ROOTS: tuple[Path, ...] = (
    Path.home() / ".local/share/Steam",
    Path.home() / ".steam/steam",
    Path.home() / ".var/app/com.valvesoftware.Steam/.local/share/Steam",
)

DEFAULT_STEAM_WORKSHOP_DIRS: tuple[Path, ...] = tuple(
    root / "steamapps/workshop/content" / WORKSHOP_APP_ID for root in DEFAULT_STEAM_ROOTS
)

_VDF_PATH_RE = re.compile(r'"path"\s+"([^"]+)"')
_HTML_TAG_RE = re.compile(r"<[^>]+>")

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
    try:
        mtime = folder.stat().st_mtime
    except OSError:
        mtime = 0.0

    return Wallpaper(
        id=folder.name,
        title=title,
        wallpaper_type=wtype,
        path=folder,
        preview_path=preview,
        description=description,
        tags=tags,
        content_rating=content_rating,
        mtime=mtime,
    )


def _parse_libraryfolders_vdf(vdf_path: Path) -> list[Path]:
    """Extract Steam library workshop content paths from a libraryfolders.vdf file."""
    if not vdf_path.is_file():
        return []
    try:
        content = vdf_path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return []

    dirs: list[Path] = []
    for match in _VDF_PATH_RE.finditer(content):
        raw_path = match.group(1).replace("\\\\", "\\")
        dirs.append(Path(raw_path) / "steamapps/workshop/content" / WORKSHOP_APP_ID)
    return dirs


def get_workshop_dirs(custom_dirs: list[str] | None = None) -> list[Path]:
    """Return deduplicated existing Steam Workshop and local wallpaper directories."""
    from .importer import get_local_wallpapers_dir

    seen: set[Path] = set()
    result: list[Path] = []

    candidates: list[Path] = list(DEFAULT_STEAM_WORKSHOP_DIRS)
    for steam_root in DEFAULT_STEAM_ROOTS:
        candidates.extend(_parse_libraryfolders_vdf(steam_root / "steamapps/libraryfolders.vdf"))
    candidates.append(get_local_wallpapers_dir())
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


def can_delete_wallpaper(
    wallpaper: Wallpaper,
    *,
    custom_dirs: list[str] | None = None,
    allowed_roots: list[Path] | None = None,
) -> bool:
    """Return True if wallpaper is a real project folder directly inside a managed root."""
    target = wallpaper.path
    try:
        if target.is_symlink() or not target.is_dir():
            return False
        if not (target / "project.json").is_file():
            return False
        resolved = target.resolve()
        raw_roots = (
            allowed_roots if allowed_roots is not None else get_workshop_dirs(custom_dirs)
        )
        roots: set[Path] = set()
        for root in raw_roots:
            try:
                roots.add(root.resolve())
            except OSError:
                continue
        return resolved.parent in roots and resolved != resolved.parent
    except OSError:
        return False


def delete_wallpaper(
    wallpaper: Wallpaper,
    *,
    custom_dirs: list[str] | None = None,
    allowed_roots: list[Path] | None = None,
) -> bool:
    """Safely delete a managed wallpaper folder (Steam Workshop, local, or custom dir)."""
    if not can_delete_wallpaper(
        wallpaper, custom_dirs=custom_dirs, allowed_roots=allowed_roots
    ):
        return False
    try:
        shutil.rmtree(wallpaper.path.resolve())
    except OSError:
        return False
    return True


def _resolve_localized_text(
    raw_text: str | None,
    fallback_key: str,
    localization: dict[str, str],
) -> str:
    text = (raw_text or "").strip()
    if text in localization:
        text = localization[text]
    text = _HTML_TAG_RE.sub("", text).strip()
    if not text or text.startswith("ui_"):
        if text == "ui_browse_properties_scheme_color":
            return "Scheme color"
        pretty = fallback_key.replace("_", " ").strip()
        return pretty[0].upper() + pretty[1:] if pretty else fallback_key
    return text


def load_wallpaper_properties(folder: Path) -> list[WallpaperProperty]:
    """Load interactive wallpaper properties from a wallpaper's project.json."""
    project_file = folder / "project.json"
    if not project_file.is_file():
        return []
    try:
        data = json.loads(project_file.read_text(encoding="utf-8", errors="ignore"))
    except Exception:
        return []
    if not isinstance(data, dict):
        return []

    general = data.get("general")
    if not isinstance(general, dict):
        return []

    raw_props = general.get("properties")
    if not isinstance(raw_props, dict):
        return []

    localization: dict[str, str] = {}
    raw_loc = general.get("localization")
    if isinstance(raw_loc, dict):
        for lang in ("en-us", "en", "de-de"):
            table = raw_loc.get(lang)
            if isinstance(table, dict):
                localization = {str(k): str(v) for k, v in table.items()}
                break

    result: list[WallpaperProperty] = []
    for key, spec in raw_props.items():
        if not isinstance(spec, dict):
            continue
        raw_type = str(spec.get("type") or "").strip().lower()
        if raw_type not in ("bool", "slider", "combo", "color", "text"):
            continue
        if raw_type == "text" and "value" not in spec:
            continue

        prop_type: PropertyType = raw_type  # type: ignore[assignment]
        label = _resolve_localized_text(spec.get("text"), str(key), localization)
        order = int(spec.get("order", 0)) if isinstance(spec.get("order"), (int, float)) else 0
        raw_val = spec.get("value")

        if prop_type == "bool":
            default_str = "1" if bool(raw_val) and str(raw_val).lower() not in ("0", "false") else "0"
            result.append(
                WallpaperProperty(
                    key=str(key), label=label, prop_type="bool", default=default_str, order=order
                )
            )
        elif prop_type == "slider":
            min_v = float(spec.get("min", 0.0))
            max_v = float(spec.get("max", 100.0))
            if max_v <= min_v:
                max_v = min_v + 100.0
            step_v = float(spec.get("step", 0.0) or 0.0)
            if step_v <= 0:
                step_v = 0.05 if (max_v - min_v) <= 5.0 else 1.0
            try:
                val_num = float(raw_val) if raw_val is not None else min_v
            except (TypeError, ValueError):
                val_num = min_v
            default_str = f"{val_num:g}"
            result.append(
                WallpaperProperty(
                    key=str(key),
                    label=label,
                    prop_type="slider",
                    default=default_str,
                    order=order,
                    min_val=min_v,
                    max_val=max_v,
                    step=step_v,
                )
            )
        elif prop_type == "combo":
            raw_opts = spec.get("options")
            options: list[tuple[str, str]] = []
            if isinstance(raw_opts, list):
                for opt in raw_opts:
                    if isinstance(opt, dict) and "value" in opt:
                        opt_val = str(opt["value"])
                        opt_lbl = _resolve_localized_text(opt.get("label"), opt_val, localization)
                        options.append((opt_lbl, opt_val))
            if not options:
                continue
            default_str = str(raw_val) if raw_val is not None else options[0][1]
            result.append(
                WallpaperProperty(
                    key=str(key),
                    label=label,
                    prop_type="combo",
                    default=default_str,
                    order=order,
                    options=tuple(options),
                )
            )
        elif prop_type == "color":
            default_str = str(raw_val).strip() if raw_val is not None else "0 0 0"
            result.append(
                WallpaperProperty(
                    key=str(key), label=label, prop_type="color", default=default_str, order=order
                )
            )
        elif prop_type == "text":
            default_str = str(raw_val) if raw_val is not None else ""
            result.append(
                WallpaperProperty(
                    key=str(key), label=label, prop_type="text", default=default_str, order=order
                )
            )

    return sorted(result, key=lambda p: (p.order, p.key.lower()))
