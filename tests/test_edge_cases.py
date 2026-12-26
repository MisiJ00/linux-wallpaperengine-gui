"""Comprehensive edge-case and boundary-condition test suite for v0.4.0."""

from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from we_gui.auto_pause import PauseArbiter, match_running_pause_apps, parse_pause_apps_text
from we_gui.config import load_config
from we_gui.engine import WallpaperEngineController
from we_gui.importer import delete_local_wallpaper, import_local_media
from we_gui.models import AppConfig, Monitor, Playlist, Profile, Wallpaper
from we_gui.playlists import pick_next_wallpaper
from we_gui.profiles import capture_current_profile, resolve_profile_assignments, upsert_profile
from we_gui.remote import run_cli_command
from we_gui.scanner import parse_wallpaper_folder
from we_gui.span import compute_span_crops, prepare_span_wallpapers


class EdgeCaseConfigTests(unittest.TestCase):
    def test_corrupt_and_non_dict_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_dir = Path(tmp) / "linux-wallpaperengine-gui"
            cfg_dir.mkdir(parents=True)
            cfg_file = cfg_dir / "config.json"

            with patch.dict(os.environ, {"XDG_CONFIG_HOME": tmp}):
                cfg_file.write_text("{not valid json", encoding="utf-8")
                self.assertEqual(load_config().sort_mode, "title_asc")

                cfg_file.write_text('["array", "root"]', encoding="utf-8")
                self.assertEqual(load_config().favorites, [])

    def test_invalid_types_and_bounds_sanitized(self) -> None:
        raw = {
            "default_settings": {
                "volume": "loud",
                "fps": None,
                "scaling": "invalid",
                "clamp": "invalid",
            },
            "wallpaper_settings": {
                "bad": "not-a-dict",
                "boolvol": {"volume": True, "fps": -5},
            },
            "sort_mode": "chaos",
            "playlists": [
                {"name": "   "},
                {"name": "Valid", "interval_minutes": -10, "order": "bogus", "wallpaper_ids": [1, "2"]},
            ],
            "profiles": [
                {"name": ""},
                {"name": "P1", "wallpapers": {"DP-1": "111", "": "skip", "DP-2": None}},
            ],
            "pause_apps": ["  blender ", "BLENDER", "", "obs"],
        }
        with tempfile.TemporaryDirectory() as tmp:
            cfg_dir = Path(tmp) / "linux-wallpaperengine-gui"
            cfg_dir.mkdir(parents=True)
            (cfg_dir / "config.json").write_text(json.dumps(raw), encoding="utf-8")
            with patch.dict(os.environ, {"XDG_CONFIG_HOME": tmp}):
                cfg = load_config()

        self.assertEqual(cfg.default_settings.volume, 50)
        self.assertEqual(cfg.default_settings.fps, 30)
        self.assertEqual(cfg.default_settings.scaling, "default")
        self.assertEqual(cfg.default_settings.clamp, "clamp")
        self.assertEqual(cfg.wallpaper_settings["boolvol"].volume, 50)
        self.assertEqual(cfg.wallpaper_settings["boolvol"].fps, 1)
        self.assertEqual(cfg.sort_mode, "title_asc")
        self.assertEqual(len(cfg.playlists), 1)
        self.assertEqual(cfg.playlists[0].interval_minutes, 1)
        self.assertEqual(cfg.playlists[0].order, "sequential")
        self.assertEqual(cfg.playlists[0].wallpaper_ids, ["1", "2"])
        self.assertEqual(len(cfg.profiles), 1)
        self.assertEqual(cfg.profiles[0].wallpapers, {"DP-1": "111"})
        self.assertEqual(cfg.pause_apps, ["blender", "obs"])


class EdgeCaseEnginePauseTests(unittest.TestCase):
    def test_is_paused_detects_externally_stopped_proc_stat(self) -> None:
        ctrl = WallpaperEngineController()
        with tempfile.TemporaryDirectory() as tmp:
            fake_stat_stopped = "12345 (linux-wallpaper) T 1 1 1 0 -1 4194304 0 0 0 0\n"
            fake_stat_running = "12345 (linux-wallpaper) S 1 1 1 0 -1 4194304 0 0 0 0\n"

            with (
                patch.object(ctrl, "get_running_pids", return_value=[12345]),
                patch.object(ctrl, "is_running", return_value=True),
                patch("we_gui.engine.Path.read_text", return_value=fake_stat_stopped),
            ):
                self.assertTrue(ctrl.is_paused())

            ctrl._paused = False
            with (
                patch.object(ctrl, "get_running_pids", return_value=[12345]),
                patch.object(ctrl, "is_running", return_value=True),
                patch("we_gui.engine.Path.read_text", return_value=fake_stat_running),
            ):
                self.assertFalse(ctrl.is_paused())

    def test_arbiter_handles_all_five_overlapping_reasons(self) -> None:
        arb = PauseArbiter()
        self.assertTrue(arb.set_reason("battery", True))
        self.assertIsNone(arb.set_reason("power_saver", True))
        self.assertIsNone(arb.set_reason("gamemode", True))
        self.assertIsNone(arb.set_reason("app:obs", True))
        self.assertIsNone(arb.set_reason("manual", True))
        self.assertEqual(arb.summary_label(), "Manual")
        self.assertIsNone(arb.set_reason("manual", False))
        self.assertEqual(arb.summary_label(), "GameMode")
        self.assertIsNone(arb.set_reason("gamemode", False))
        self.assertEqual(arb.summary_label(), "Battery")
        self.assertIsNone(arb.set_reason("battery", False))
        self.assertEqual(arb.summary_label(), "Power saver")
        self.assertIsNone(arb.set_reason("power_saver", False))
        self.assertEqual(arb.summary_label(), "obs")
        self.assertFalse(arb.set_reason("app:obs", False))
        self.assertEqual(arb.summary_label(), "")

    def test_match_apps_handles_empty_rules_and_vanished_proc(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proc = Path(tmp)
            # Dir without comm file simulates vanished process
            (proc / "99999").mkdir()
            self.assertEqual(match_running_pause_apps(["", "   "], proc_root=proc), [])
            self.assertEqual(match_running_pause_apps(["blender"], proc_root=proc), [])
            self.assertEqual(parse_pause_apps_text(" , , "), [])


class EdgeCaseSpanAndProfileTests(unittest.TestCase):
    def test_span_extreme_aspect_and_large_gap(self) -> None:
        mons = [
            Monitor(name="L", x=0, y=0, width=3840, height=2160),
            Monitor(name="R", x=10000, y=500, width=1080, height=1920),
        ]
        crops = compute_span_crops(mons, 1920, 1080)
        for name, (cw, ch, cx, cy) in crops.items():
            self.assertGreaterEqual(cw, 2, name)
            self.assertGreaterEqual(ch, 2, name)
            self.assertGreaterEqual(cx, 0, name)
            self.assertGreaterEqual(cy, 0, name)
            self.assertLessEqual(cx + cw, 1920, name)
            self.assertLessEqual(cy + ch, 1080, name)

        self.assertEqual(compute_span_crops([], 1920, 1080), {})
        self.assertEqual(compute_span_crops(mons, 0, 1080), {})

    def test_span_layout_change_changes_cache_key_and_error_cleans_up(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wp_dir = Path(tmp) / "wp"
            wp_dir.mkdir()
            (wp_dir / "v.mp4").write_bytes(b"video")
            (wp_dir / "project.json").write_text(
                json.dumps({"title": "V", "type": "video", "file": "v.mp4"})
            )
            wp = Wallpaper(id="v", title="V", wallpaper_type="video", path=wp_dir)
            cache = Path(tmp) / "cache"
            m1 = Monitor(name="A", x=0, y=0, width=1920, height=1080)
            m2 = Monitor(name="B", x=1920, y=0, width=1920, height=1080)

            with (
                patch("we_gui.span.shutil.which", return_value="/usr/bin/ffmpeg"),
                patch("we_gui.span.probe_video_dimensions", return_value=(3840, 1080)),
                patch("we_gui.span.pick_ffmpeg_video_encoder", return_value=("libvpx", ".webm")),
                patch("we_gui.span.subprocess.run", return_value=MagicMock(returncode=1)),
            ):
                shared, cropped = prepare_span_wallpapers(wp, [m1, m2], cache_root=cache)
            self.assertFalse(cropped)
            self.assertEqual(shared, {"A": wp, "B": wp})
            self.assertEqual(list(cache.iterdir()), [])

    def test_profile_span_capture_and_rename(self) -> None:
        cfg = AppConfig(span_mode=True, span_wallpaper_id="w1", active_wallpapers={"A": "w1", "B": "w1"})
        p = capture_current_profile(cfg, "Cinema")
        upsert_profile(cfg, p)
        cfg.active_profile = "Cinema"
        upsert_profile(cfg, Profile(name="Movies", span_mode=True, span_wallpaper_id="w1"), previous_name="Cinema")
        self.assertEqual(cfg.active_profile, "Movies")

        assignments, audio, pls, warnings = resolve_profile_assignments(
            Profile(name="Empty", wallpapers={}), ["A"], {}, set()
        )
        self.assertEqual(assignments, {})
        self.assertEqual(audio, "")
        self.assertEqual(pls, {})
        self.assertEqual(warnings, [])


class EdgeCaseScannerPlaylistRemoteTests(unittest.TestCase):
    def test_scanner_handles_non_utf8_and_array_project_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bad1 = Path(tmp) / "1"
            bad1.mkdir()
            (bad1 / "project.json").write_bytes(b"\xff\xfe\x00\x01")
            self.assertIsNone(parse_wallpaper_folder(bad1))

            bad2 = Path(tmp) / "2"
            bad2.mkdir()
            (bad2 / "project.json").write_text("[1, 2, 3]", encoding="utf-8")
            self.assertIsNone(parse_wallpaper_folder(bad2))

    def test_playlist_duplicates_and_all_missing(self) -> None:
        pl = Playlist(name="D", wallpaper_ids=["a", "a", "b", "b"], order="sequential")
        self.assertEqual(pick_next_wallpaper(pl, "a", {"a", "b"}), "b")
        self.assertEqual(pick_next_wallpaper(pl, "b", {"a", "b"}), "a")
        self.assertIsNone(pick_next_wallpaper(pl, "a", {"z"}))

    def test_remote_empty_status_and_error_codes(self) -> None:
        with (
            patch("we_gui.remote._call_dbus", return_value=(False, None)),
            patch("we_gui.remote.load_config", return_value=AppConfig()),
            patch("we_gui.remote.WallpaperEngineController") as mock_cls,
        ):
            mock_cls.return_value.is_running.return_value = False
            mock_cls.return_value.is_paused.return_value = False
            mock_cls.return_value.binary = None

            rc, out = run_cli_command(["--status", "--json"])
            self.assertEqual(rc, 0)
            data = json.loads(out)
            self.assertFalse(data["running"])
            self.assertEqual(data["active_wallpapers"], {})

            rc, _ = run_cli_command(["--pause"])
            self.assertEqual(rc, 1)

            rc, _ = run_cli_command(["--next"])
            self.assertEqual(rc, 1)

    def test_importer_refuses_workshop_id_delete(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "local"
            root.mkdir()
            ws = root / "1234567890"
            ws.mkdir()
            wp = Wallpaper(id="1234567890", title="WS", wallpaper_type="scene", path=ws)
            self.assertFalse(delete_local_wallpaper(wp, dest_root=root))
            self.assertTrue(ws.is_dir())

    def test_importer_no_extension_file_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "README"
            src.write_text("hi")
            with self.assertRaises(ValueError):
                import_local_media(src, dest_root=Path(tmp) / "local")


if __name__ == "__main__":
    unittest.main()
