"""Unit tests for local media importer (video, GIF, image, and deletion safety)."""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import struct
import tempfile
import unittest
from unittest.mock import patch
import zlib

from we_gui.importer import (
    delete_local_wallpaper,
    import_local_media,
    is_local_wallpaper,
    slugify_title,
)
from we_gui.models import Wallpaper


def _write_tiny_png(path: Path, width: int, height: int) -> None:
    def chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    raw_rows = b"".join(b"\x00" + b"\x40\x80\xc0" * width for _ in range(height))
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw_rows)) + chunk(b"IEND", b"")
    path.write_bytes(png)


class ImporterTests(unittest.TestCase):
    def test_slugify_title_handles_special_chars(self) -> None:
        self.assertEqual(slugify_title("Café & Rain! 2026"), "cafe-rain-2026")
        self.assertEqual(slugify_title("!!!"), "media")
        self.assertLessEqual(len(slugify_title("a" * 80)), 32)

    def test_import_gif_and_duplicate_uniqueness(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "local"
            src = Path(tmp) / "my anim.gif"
            src.write_bytes(b"GIF89a\x01\x00\x01\x00\x00\x00\x00;")

            wp1 = import_local_media(src, dest_root=root)
            wp2 = import_local_media(src, dest_root=root)
            self.assertNotEqual(wp1.id, wp2.id)
            self.assertTrue(wp1.id.startswith("local-my-anim-"))
            self.assertEqual(wp1.wallpaper_type, "video")
            self.assertEqual(wp1.preview_path, wp1.path / "preview.gif")
            self.assertTrue((wp1.path / "media.gif").is_file())
            self.assertIn("Local", wp1.tags)
            self.assertTrue(is_local_wallpaper(wp1, dest_root=root))

            meta = json.loads((wp1.path / "project.json").read_text())
            self.assertTrue(meta["local_source"])

            self.assertTrue(delete_local_wallpaper(wp1, dest_root=root))
            self.assertFalse(wp1.path.exists())

    def test_import_video_without_ffmpeg_still_succeeds(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "local"
            src = Path(tmp) / "clip.mp4"
            src.write_bytes(b"fake-video-data")

            with patch("we_gui.importer._extract_video_preview", return_value=False):
                wp = import_local_media(src, dest_root=root)
            self.assertEqual(wp.wallpaper_type, "video")
            self.assertIsNone(wp.preview_path)
            self.assertTrue((wp.path / "media.mp4").is_file())

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg not installed")
    def test_import_odd_dimension_png_with_real_ffmpeg(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "local"
            src = Path(tmp) / "Schönes Bild & Test.png"
            _write_tiny_png(src, 17, 13)

            wp = import_local_media(src, dest_root=root)
            self.assertTrue(wp.path.is_dir())
            self.assertEqual(wp.title, "Schönes Bild & Test")
            self.assertEqual(wp.preview_path, wp.path / "preview.png")
            meta = json.loads((wp.path / "project.json").read_text())
            media_file = wp.path / str(meta["file"])
            self.assertTrue(media_file.is_file())
            self.assertGreater(media_file.stat().st_size, 0)

    def test_errors_and_cleanup_on_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "local"
            with self.assertRaises(FileNotFoundError):
                import_local_media(Path(tmp) / "missing.mp4", dest_root=root)

            bad = Path(tmp) / "notes.txt"
            bad.write_text("hi")
            with self.assertRaises(ValueError):
                import_local_media(bad, dest_root=root)

            img = Path(tmp) / "pic.png"
            _write_tiny_png(img, 4, 4)
            with patch("we_gui.importer.pick_ffmpeg_video_encoder", return_value=None):
                with self.assertRaises(RuntimeError):
                    import_local_media(img, dest_root=root)
            self.assertEqual(list(root.iterdir()), [])

    def test_delete_refuses_external_or_traversal_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "local"
            root.mkdir()
            outside = Path(tmp) / "outside"
            outside.mkdir()
            (outside / "keep.txt").write_text("safe")

            fake_ext = Wallpaper(
                id="local-evil-12345678",
                title="Evil",
                wallpaper_type="video",
                path=outside,
            )
            self.assertFalse(delete_local_wallpaper(fake_ext, dest_root=root))
            self.assertTrue((outside / "keep.txt").is_file())

            symlink_dir = root / "local-sym-12345678"
            symlink_dir.symlink_to(outside)
            fake_sym = Wallpaper(
                id="local-sym-12345678",
                title="Sym",
                wallpaper_type="video",
                path=symlink_dir,
            )
            self.assertFalse(delete_local_wallpaper(fake_sym, dest_root=root))
            self.assertTrue((outside / "keep.txt").is_file())


if __name__ == "__main__":
    unittest.main()
