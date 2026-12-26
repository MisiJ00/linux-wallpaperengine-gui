"""Unit tests for multi-monitor profile capture, CRUD, and resolution."""

from __future__ import annotations

from pathlib import Path
import unittest

from we_gui.models import AppConfig, Profile, Wallpaper
from we_gui.profiles import (
    capture_current_profile,
    delete_profile,
    get_profile,
    resolve_profile_assignments,
    upsert_profile,
)


class ProfileTests(unittest.TestCase):
    def test_capture_upsert_rename_and_delete(self) -> None:
        cfg = AppConfig(
            active_wallpapers={"DP-2": "111", "DP-3": "222"},
            audio_monitor="DP-2",
            active_playlists={"DP-2": "Chill"},
            span_mode=True,
            span_wallpaper_id="111",
        )
        prof = capture_current_profile(cfg, "  Work  ")
        self.assertEqual(prof.name, "Work")
        self.assertEqual(prof.wallpapers, {"DP-2": "111", "DP-3": "222"})
        self.assertTrue(prof.span_mode)

        upsert_profile(cfg, prof)
        cfg.active_profile = "Work"
        self.assertIsNotNone(get_profile(cfg, "Work"))

        renamed = Profile(name="Office", wallpapers={"DP-2": "111"})
        upsert_profile(cfg, renamed, previous_name="Work")
        self.assertIsNone(get_profile(cfg, "Work"))
        self.assertEqual(cfg.active_profile, "Office")

        self.assertTrue(delete_profile(cfg, "Office"))
        self.assertFalse(delete_profile(cfg, "Office"))
        self.assertEqual(cfg.active_profile, "")

    def test_resolve_profile_handles_disconnected_monitors_and_missing_items(self) -> None:
        wp1 = Wallpaper(id="111", title="One", wallpaper_type="scene", path=Path("/tmp/1"))
        prof = Profile(
            name="Dual",
            wallpapers={"DP-2": "111", "DP-3": "missing", "HDMI-1": "111"},
            audio_monitor="HDMI-1",
            active_playlists={"DP-2": "Chill", "DP-3": "Gone", "HDMI-1": "Chill"},
        )
        assignments, audio_mon, playlists, warnings = resolve_profile_assignments(
            prof,
            connected_monitors=["DP-2", "DP-3"],
            available_wallpapers={"111": wp1},
            available_playlists={"Chill"},
        )
        self.assertEqual(assignments, {"DP-2": wp1})
        self.assertEqual(audio_mon, "")
        self.assertEqual(playlists, {"DP-2": "Chill"})
        self.assertTrue(any("HDMI-1" in w for w in warnings))
        self.assertTrue(any("missing" in w for w in warnings))
        self.assertTrue(any("Gone" in w for w in warnings))


if __name__ == "__main__":
    unittest.main()
