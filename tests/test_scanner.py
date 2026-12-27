"""Unit tests for the Steam Workshop wallpaper scanner."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from we_gui.models import Wallpaper
from we_gui.scanner import (
    _parse_libraryfolders_vdf,
    can_delete_wallpaper,
    delete_wallpaper,
    load_wallpaper_properties,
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
            self.assertGreater(wp.mtime, 0.0)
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

    def test_load_wallpaper_properties(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "999"
            folder.mkdir()
            (folder / "project.json").write_text(
                json.dumps(
                    {
                        "title": "Prop Test",
                        "type": "scene",
                        "general": {
                            "localization": {
                                "en-us": {"ui_mode": "Render Mode", "ui_opt_a": "Fast"}
                            },
                            "properties": {
                                "schemecolor": {
                                    "type": "color",
                                    "text": "ui_browse_properties_scheme_color",
                                    "value": "0.1 0.2 0.3",
                                    "order": 1,
                                },
                                "speed": {
                                    "type": "slider",
                                    "text": "Speed",
                                    "min": 0,
                                    "max": 2,
                                    "value": 1.5,
                                    "order": 2,
                                },
                                "glow": {
                                    "type": "bool",
                                    "text": "Enable Glow",
                                    "value": True,
                                    "order": 3,
                                },
                                "mode": {
                                    "type": "combo",
                                    "text": "ui_mode",
                                    "value": "1",
                                    "order": 4,
                                    "options": [{"label": "ui_opt_a", "value": "1"}],
                                },
                            },
                        },
                    }
                ),
                encoding="utf-8",
            )
            props = load_wallpaper_properties(folder)

        self.assertEqual([p.key for p in props], ["schemecolor", "speed", "glow", "mode"])
        self.assertEqual(props[0].label, "Scheme color")
        self.assertEqual(props[1].default, "1.5")
        self.assertEqual(props[2].default, "1")
        self.assertEqual(props[3].label, "Render Mode")
        self.assertEqual(props[3].options, (("Fast", "1"),))

    def test_delete_wallpaper_allows_managed_folders_and_blocks_unsafe_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            workshop_root = Path(tmp) / "workshop" / "431960"
            workshop_root.mkdir(parents=True)
            wp_dir = workshop_root / "2849102345"
            wp_dir.mkdir()
            (wp_dir / "project.json").write_text(
                json.dumps({"title": "Neon City", "type": "scene"}),
                encoding="utf-8",
            )
            (wp_dir / "scene.pkg").write_bytes(b"pkg-data")

            wp = parse_wallpaper_folder(wp_dir)
            self.assertIsNotNone(wp)
            assert wp is not None
            self.assertTrue(can_delete_wallpaper(wp, allowed_roots=[workshop_root]))
            self.assertTrue(delete_wallpaper(wp, allowed_roots=[workshop_root]))
            self.assertFalse(wp_dir.exists())

            # Outside directory with project.json must be refused
            outside = Path(tmp) / "outside"
            outside.mkdir()
            (outside / "project.json").write_text(
                json.dumps({"title": "Outside", "type": "scene"}),
                encoding="utf-8",
            )
            wp_outside = Wallpaper(
                id="outside", title="Outside", wallpaper_type="scene", path=outside
            )
            self.assertFalse(can_delete_wallpaper(wp_outside, allowed_roots=[workshop_root]))
            self.assertFalse(delete_wallpaper(wp_outside, allowed_roots=[workshop_root]))
            self.assertTrue(outside.is_dir())

            # Symlink inside workshop_root pointing outside must be refused
            sym_dir = workshop_root / "999999"
            sym_dir.symlink_to(outside)
            wp_sym = Wallpaper(
                id="999999", title="Symlink", wallpaper_type="scene", path=sym_dir
            )
            self.assertFalse(can_delete_wallpaper(wp_sym, allowed_roots=[workshop_root]))
            self.assertFalse(delete_wallpaper(wp_sym, allowed_roots=[workshop_root]))
            self.assertTrue(outside.is_dir())

            # Folder inside workshop_root without project.json must be refused
            no_proj = workshop_root / "no_project"
            no_proj.mkdir()
            wp_no_proj = Wallpaper(
                id="no_project", title="NoProj", wallpaper_type="scene", path=no_proj
            )
            self.assertFalse(can_delete_wallpaper(wp_no_proj, allowed_roots=[workshop_root]))
            self.assertFalse(delete_wallpaper(wp_no_proj, allowed_roots=[workshop_root]))
            self.assertTrue(no_proj.is_dir())

            # Deleting the root directory itself must be refused even with project.json
            (workshop_root / "project.json").write_text(
                json.dumps({"title": "Root", "type": "scene"}),
                encoding="utf-8",
            )
            wp_root = Wallpaper(
                id="431960", title="Root", wallpaper_type="scene", path=workshop_root
            )
            self.assertFalse(can_delete_wallpaper(wp_root, allowed_roots=[workshop_root]))
            self.assertFalse(delete_wallpaper(wp_root, allowed_roots=[workshop_root]))
            self.assertTrue(workshop_root.is_dir())


if __name__ == "__main__":
    unittest.main()
