"""Multi-monitor span geometry math and cached per-monitor video slicing."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path

from .importer import pick_ffmpeg_video_encoder
from .models import Monitor, Wallpaper


def get_span_cache_dir() -> Path:
    """Return the XDG cache directory for cropped multi-monitor span videos."""
    xdg = os.environ.get("XDG_CACHE_HOME")
    base = Path(xdg) if xdg else Path.home() / ".cache"
    return base / "linux-wallpaperengine-gui" / "span-cache"


def _ensure_even_bounds(val: int, max_val: int) -> int:
    v = max(2, min(val, max_val - (max_val % 2) if max_val >= 2 else max_val))
    if v > 2 and v % 2 != 0:
        v -= 1
    return max(2, v) if max_val >= 2 else max(1, max_val)


def compute_span_crops(
    monitors: list[Monitor],
    media_w: int,
    media_h: int,
) -> dict[str, tuple[int, int, int, int]]:
    """Compute centered cover-scaled crop rects (w, h, x, y) per monitor."""
    if not monitors or media_w <= 0 or media_h <= 0:
        return {}

    has_real_geom = all(m.width > 0 and m.height > 0 for m in monitors)
    if has_real_geom:
        rects = {m.name: (m.x, m.y, m.width, m.height) for m in monitors}
    else:
        # Unknown geometry fallback: equal horizontal side-by-side tiles
        tile_w = 1920
        tile_h = 1080
        rects = {m.name: (idx * tile_w, 0, tile_w, tile_h) for idx, m in enumerate(monitors)}

    min_x = min(rx for rx, _ry, _rw, _rh in rects.values())
    min_y = min(ry for _rx, ry, _rw, _rh in rects.values())
    max_x = max(rx + rw for rx, _ry, rw, _rh in rects.values())
    max_y = max(ry + rh for _rx, ry, _rw, rh in rects.values())

    total_w = max(1, max_x - min_x)
    total_h = max(1, max_y - min_y)

    # Cover-scale the virtual monitor bounding box onto the source media
    scale = min(media_w / total_w, media_h / total_h)
    used_w = total_w * scale
    used_h = total_h * scale
    offset_x = (media_w - used_w) / 2.0
    offset_y = (media_h - used_h) / 2.0

    crops: dict[str, tuple[int, int, int, int]] = {}
    for name, (rx, ry, rw, rh) in rects.items():
        cx = int(round(offset_x + (rx - min_x) * scale))
        cy = int(round(offset_y + (ry - min_y) * scale))
        cw = int(round(rw * scale))
        ch = int(round(rh * scale))

        cw = _ensure_even_bounds(cw, media_w)
        ch = _ensure_even_bounds(ch, media_h)
        cx = max(0, min(cx, max(0, media_w - cw)))
        cy = max(0, min(cy, max(0, media_h - ch)))
        crops[name] = (cw, ch, cx, cy)

    return crops


def find_wallpaper_media_file(wallpaper: Wallpaper) -> Path | None:
    """Return the main video file path declared in project.json for video wallpapers."""
    if wallpaper.wallpaper_type != "video":
        return None
    project_file = wallpaper.path / "project.json"
    if not project_file.is_file():
        return None
    try:
        data = json.loads(project_file.read_text(encoding="utf-8", errors="ignore"))
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    raw_file = data.get("file")
    if not raw_file or not isinstance(raw_file, str):
        return None
    candidate = wallpaper.path / raw_file
    if candidate.is_file():
        return candidate
    return None


def probe_video_dimensions(media_path: Path) -> tuple[int, int] | None:
    """Probe (width, height) of the first video stream via ffprobe."""
    ffprobe = shutil.which("ffprobe")
    if not ffprobe or not media_path.is_file():
        return None
    try:
        out = subprocess.check_output(
            [
                ffprobe,
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=width,height",
                "-of",
                "csv=p=0:s=x",
                str(media_path),
            ],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=10.0,
        ).strip()
        line = out.splitlines()[0].strip() if out else ""
        parts = line.split("x")
        if len(parts) != 2:
            return None
        w, h = int(parts[0]), int(parts[1])
        return (w, h) if w > 0 and h > 0 else None
    except Exception:
        return None


def _layout_cache_key(
    wallpaper: Wallpaper, media_path: Path, monitors: list[Monitor]
) -> str:
    st = media_path.stat()
    layout = tuple(
        (m.name, m.x, m.y, m.width, m.height)
        for m in sorted(monitors, key=lambda mon: mon.name)
    )
    payload = json.dumps(
        {
            "wid": wallpaper.id,
            "mtime": round(st.st_mtime, 3),
            "size": st.st_size,
            "layout": layout,
        },
        sort_keys=True,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()[:16]


def _encoder_args(encoder: str) -> list[str]:
    if encoder in ("libvpx", "libvpx-vp9"):
        return ["-c:v", encoder, "-b:v", "0", "-crf", "28", "-deadline", "realtime", "-cpu-used", "5"]
    if encoder == "libx264":
        return ["-c:v", encoder, "-crf", "20", "-preset", "veryfast", "-movflags", "+faststart"]
    return ["-c:v", encoder, "-q:v", "3"]


def prepare_span_wallpapers(
    wallpaper: Wallpaper,
    monitors: list[Monitor],
    *,
    cache_root: Path | None = None,
) -> tuple[dict[str, Wallpaper], bool]:
    """Prepare per-monitor wallpapers for span mode.

    Returns (assignments_by_monitor, was_cropped). For video wallpapers with ffmpeg/ffprobe
    available, generates and caches cropped slices per monitor. Falls back cleanly to a
    shared-source synchronized assignment for scenes or on any ffmpeg error.
    """
    from .scanner import parse_wallpaper_folder

    if not monitors:
        return {}, False
    if len(monitors) == 1:
        return {monitors[0].name: wallpaper}, False

    shared = {m.name: wallpaper for m in monitors}
    media_path = find_wallpaper_media_file(wallpaper)
    ffmpeg = shutil.which("ffmpeg")
    if media_path is None or not ffmpeg:
        return shared, False

    dims = probe_video_dimensions(media_path)
    if dims is None:
        return shared, False

    picked = pick_ffmpeg_video_encoder()
    if picked is None:
        return shared, False
    encoder, out_ext = picked

    crops = compute_span_crops(monitors, dims[0], dims[1])
    if not crops:
        return shared, False

    root = (cache_root if cache_root is not None else get_span_cache_dir()).resolve()
    key = _layout_cache_key(wallpaper, media_path, monitors)
    bundle_dir = root / key

    cached_assignments: dict[str, Wallpaper] = {}
    all_cached = True
    for mon in monitors:
        safe_mon = "".join(c if c.isalnum() or c in "-_" else "_" for c in mon.name)
        mon_dir = bundle_dir / safe_mon
        wp = parse_wallpaper_folder(mon_dir)
        media_out = mon_dir / f"media{out_ext}"
        if wp is not None and media_out.is_file() and media_out.stat().st_size > 0:
            cached_assignments[mon.name] = wp
        else:
            all_cached = False
            break
    if all_cached and len(cached_assignments) == len(monitors):
        return cached_assignments, True

    result: dict[str, Wallpaper] = {}
    try:
        bundle_dir.mkdir(parents=True, exist_ok=True)
        for idx, mon in enumerate(monitors):
            cw, ch, cx, cy = crops[mon.name]
            safe_mon = "".join(c if c.isalnum() or c in "-_" else "_" for c in mon.name)
            mon_dir = bundle_dir / safe_mon
            mon_dir.mkdir(parents=True, exist_ok=True)
            media_name = f"media{out_ext}"
            media_out = mon_dir / media_name

            cmd = [
                ffmpeg,
                "-y",
                "-v",
                "error",
                "-i",
                str(media_path),
                "-vf",
                f"crop={cw}:{ch}:{cx}:{cy}",
                *_encoder_args(encoder),
                "-pix_fmt",
                "yuv420p",
            ]
            if idx == 0:
                cmd.extend(["-c:a", "copy"] if out_ext == media_path.suffix.lower() else ["-an"])
            else:
                cmd.append("-an")
            cmd.append(str(media_out))

            res = subprocess.run(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=120.0,
                check=False,
            )
            if res.returncode != 0 or not media_out.is_file() or media_out.stat().st_size == 0:
                raise RuntimeError("ffmpeg crop failed")

            meta = {
                "title": f"{wallpaper.title} ({mon.name})",
                "type": "video",
                "file": media_name,
                "tags": list(wallpaper.tags),
                "span_parent": wallpaper.id,
            }
            (mon_dir / "project.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
            wp = parse_wallpaper_folder(mon_dir)
            if wp is None:
                raise RuntimeError("Failed to parse cached span slice")
            result[mon.name] = wp
        return result, True
    except Exception:
        shutil.rmtree(bundle_dir, ignore_errors=True)
        return shared, False
