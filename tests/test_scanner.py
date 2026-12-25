"""Unit tests for the Steam Workshop wallpaper scanner."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from we_gui.scanner import (
    _parse_libraryfolders_vdf,
    parse_wallpaper_folder,
    scan_wallpapers,
)


class ScannerTests(unittest.TestCase):
    def test_parse_valid_scene_wallpaper(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "2849102345"
            folder.mkdir()
            (folder / "preview.jpg").write_bytes(b"fake-jpg")
            (folder / "project.json").write_text(
                json.dumps(
                    {
                        "title": "Cyberpunk Rain",
                        "type": "Scene",
                        "preview": "preview.jpg",
                        "tags": ["Cyberpunk", "Sci-Fi"],
                        "description": "Neon city",
                    }
                ),
                encoding="utf-8",
            )

            wp = parse_wallpaper_folder(folder)
            self.assertIsNotNone(wp)
            assert wp is not None
            self.assertEqual(wp.id, "2849102345")
            self.assertEqual(wp.title, "Cyberpunk Rain")
            self.assertEqual(wp.wallpaper_type, "scene")
            self.assertEqual(wp.preview_path, folder / "preview.jpg")
            self.assertEqual(wp.tags, ("Cyberpunk", "Sci-Fi"))
            self.assertTrue(wp.matches_query("cyber"))
            self.assertTrue(wp.matches_query("sci-fi"))
            self.assertTrue(wp.matches_query("284910"))
            self.assertFalse(wp.matches_query("nature"))

    def test_scan_sorts_alphabetically_and_skips_invalid(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            for wid, title, wtype in (
                ("222", "Zebra", "video"),
                ("111", "Aurora", "scene"),
            ):
                d = root / wid
                d.mkdir()
                (d / "project.json").write_text(
                    json.dumps({"title": title, "type": wtype}),
                    encoding="utf-8",
                )

            # Invalid directory without project.json
            (root / "invalid").mkdir()

            with (
                patch("we_gui.scanner.DEFAULT_STEAM_WORKSHOP_DIRS", ()),
                patch("we_gui.scanner.DEFAULT_STEAM_ROOTS", ()),
            ):
                wallpapers = scan_wallpapers(custom_dirs=[str(root)])

            self.assertEqual([w.title for w in wallpapers], ["Aurora", "Zebra"])

    def test_parse_libraryfolders_vdf(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            vdf = Path(tmp) / "libraryfolders.vdf"
            vdf.write_text(
                '"libraryfolders"\n{\n\t"0"\n\t{\n\t\t"path"\t\t"/mnt/games/SteamLibrary"\n\t}\n}\n',
                encoding="utf-8",
            )
            dirs = _parse_libraryfolders_vdf(vdf)
            self.assertEqual(
                dirs,
                [Path("/mnt/games/SteamLibrary/steamapps/workshop/content/431960")],
            )


if __name__ == "__main__":
    unittest.main()
