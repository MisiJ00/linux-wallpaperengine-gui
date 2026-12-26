"""Local video, GIF, and static image importer into Wallpaper Engine format."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import unicodedata
import uuid
from pathlib import Path

from .models import Wallpaper

VIDEO_EXTENSIONS: frozenset[str] = frozenset({".mp4", ".webm", ".mkv", ".mov", ".avi", ".m4v"})
GIF_EXTENSIONS: frozenset[str] = frozenset({".gif"})
IMAGE_EXTENSIONS: frozenset[str] = frozenset({".png", ".jpg", ".jpeg", ".webp", ".bmp"})
SUPPORTED_MEDIA_EXTENSIONS: frozenset[str] = VIDEO_EXTENSIONS | GIF_EXTENSIONS | IMAGE_EXTENSIONS

_ENCODER_CANDIDATES: tuple[tuple[str, str], ...] = (
    ("libvpx", ".webm"),
    ("libvpx-vp9", ".webm"),
    ("libx264", ".mp4"),
    ("mpeg4", ".mp4"),
)
_SLUG_RE = re.compile(r"[^a-z0-9]+")


def get_local_wallpapers_dir() -> Path:
    """Return the XDG data directory for locally imported wallpapers."""
    xdg = os.environ.get("XDG_DATA_HOME")
    base = Path(xdg) if xdg else Path.home() / ".local/share"
    return base / "linux-wallpaperengine-gui" / "local-wallpapers"


def slugify_title(name: str) -> str:
    """Convert a title into a safe ASCII slug (max 32 chars, fallback 'media')."""
    normalized = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii")
    slug = _SLUG_RE.sub("-", normalized.lower()).strip("-")
    slug = slug[:32].strip("-")
    return slug or "media"


def pick_ffmpeg_video_encoder() -> tuple[str, str] | None:
    """Inspect available ffmpeg encoders and return (encoder_name, file_ext), or None."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return None
    try:
        out = subprocess.check_output(
            [ffmpeg, "-hide_banner", "-encoders"],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=5.0,
        )
    except Exception:
        return None
    for encoder, ext in _ENCODER_CANDIDATES:
        if re.search(rf"\b{re.escape(encoder)}\b", out):
            return encoder, ext
    return None


def _encoder_args(encoder: str) -> list[str]:
    if encoder in ("libvpx", "libvpx-vp9"):
        return ["-c:v", encoder, "-b:v", "0", "-crf", "30", "-deadline", "realtime", "-cpu-used", "5"]
    if encoder == "libx264":
        return ["-c:v", encoder, "-crf", "22", "-preset", "veryfast", "-movflags", "+faststart"]
    return ["-c:v", encoder, "-q:v", "4"]


def _extract_video_preview(video_path: Path, preview_path: Path) -> bool:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return False
    for seek in ("00:00:01", "00:00:00"):
        try:
            res = subprocess.run(
                [
                    ffmpeg,
                    "-y",
                    "-v",
                    "error",
                    "-ss",
                    seek,
                    "-i",
                    str(video_path),
                    "-frames:v",
                    "1",
                    "-q:v",
                    "3",
                    str(preview_path),
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=15.0,
                check=False,
            )
            if res.returncode == 0 and preview_path.is_file() and preview_path.stat().st_size > 0:
                return True
        except Exception:
            continue
    preview_path.unlink(missing_ok=True)
    return False


def _encode_static_image_video(image_path: Path, out_path: Path, encoder: str) -> None:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("ffmpeg is required to import static images")
    cmd = [
        ffmpeg,
        "-y",
        "-v",
        "error",
        "-loop",
        "1",
        "-i",
        str(image_path),
        "-t",
        "1",
        "-r",
        "1",
        "-vf",
        "scale=trunc(iw/2)*2:trunc(ih/2)*2",
        "-pix_fmt",
        "yuv420p",
        *_encoder_args(encoder),
        "-an",
        str(out_path),
    ]
    res = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=30.0,
        check=False,
    )
    if res.returncode != 0 or not out_path.is_file() or out_path.stat().st_size == 0:
        detail = (res.stderr or "").strip() or f"ffmpeg exited with code {res.returncode}"
        raise RuntimeError(f"Failed to encode image wallpaper: {detail}")


def import_local_media(
    source: Path,
    *,
    title: str | None = None,
    dest_root: Path | None = None,
) -> Wallpaper:
    """Import a local video, GIF, or static image into Wallpaper Engine folder layout."""
    from .scanner import parse_wallpaper_folder

    src = Path(source).expanduser()
    if not src.exists() or not src.is_file():
        raise FileNotFoundError(f"Media file not found: {src}")

    ext = src.suffix.lower()
    if ext not in SUPPORTED_MEDIA_EXTENSIONS:
        raise ValueError(f"Unsupported media format: {ext or '(none)'}")

    clean_title = (title if title is not None else src.stem).strip() or src.stem or "Local Media"
    root = (dest_root if dest_root is not None else get_local_wallpapers_dir()).resolve()
    root.mkdir(parents=True, exist_ok=True)

    slug = slugify_title(clean_title)
    folder = root / f"local-{slug}-{uuid.uuid4().hex[:8]}"
    while folder.exists():
        folder = root / f"local-{slug}-{uuid.uuid4().hex[:8]}"
    folder.mkdir(parents=True)

    try:
        preview_name: str | None = None
        media_name: str

        if ext in VIDEO_EXTENSIONS:
            media_name = f"media{ext}"
            media_path = folder / media_name
            shutil.copy2(src, media_path)
            preview_path = folder / "preview.jpg"
            if _extract_video_preview(media_path, preview_path):
                preview_name = "preview.jpg"
        elif ext in GIF_EXTENSIONS:
            media_name = "media.gif"
            preview_name = "preview.gif"
            shutil.copy2(src, folder / media_name)
            shutil.copy2(src, folder / preview_name)
        else:
            picked = pick_ffmpeg_video_encoder()
            if picked is None:
                raise RuntimeError("ffmpeg with a supported video encoder is required for images")
            encoder, out_ext = picked
            preview_name = f"preview{ext}"
            shutil.copy2(src, folder / preview_name)
            media_name = f"media{out_ext}"
            _encode_static_image_video(src, folder / media_name, encoder)

        project: dict[str, object] = {
            "title": clean_title,
            "type": "video",
            "file": media_name,
            "tags": ["Local"],
            "local_source": True,
        }
        if preview_name:
            project["preview"] = preview_name

        (folder / "project.json").write_text(json.dumps(project, indent=2), encoding="utf-8")

        wp = parse_wallpaper_folder(folder)
        if wp is None:
            raise RuntimeError("Failed to parse imported wallpaper metadata")
        return wp
    except Exception:
        shutil.rmtree(folder, ignore_errors=True)
        raise


def is_local_wallpaper(wallpaper: Wallpaper, *, dest_root: Path | None = None) -> bool:
    """Return True strictly when wallpaper lives directly inside the local wallpapers directory."""
    try:
        root = (dest_root if dest_root is not None else get_local_wallpapers_dir()).resolve()
        wp_path = wallpaper.path.resolve()
        return wp_path.parent == root and wallpaper.id.startswith("local-")
    except OSError:
        return False


def delete_local_wallpaper(wallpaper: Wallpaper, *, dest_root: Path | None = None) -> bool:
    """Safely delete a locally imported wallpaper folder; refuse Workshop/external paths."""
    if not is_local_wallpaper(wallpaper, dest_root=dest_root):
        return False
    target = wallpaper.path
    if target.is_symlink() or not target.is_dir():
        return False
    root = (dest_root if dest_root is not None else get_local_wallpapers_dir()).resolve()
    resolved = target.resolve()
    if resolved.parent != root:
        return False
    shutil.rmtree(resolved)
    return True
