"""Unit tests for playlist CRUD and rotation selection logic."""

from __future__ import annotations

import random
import unittest

from we_gui.models import AppConfig, Playlist
from we_gui.playlists import (
    delete_playlist,
    get_playlist,
    pick_next_wallpaper,
    toggle_wallpaper_in_playlist,
    upsert_playlist,
)


class PlaylistTests(unittest.TestCase):
    def test_sequential_wrap_around_and_missing_filtering(self) -> None:
        pl = Playlist(name="Desk", wallpaper_ids=["a", "missing", "b", "c"], order="sequential")
        available = {"a", "b", "c"}
        self.assertEqual(pick_next_wallpaper(pl, None, available), "a")
        self.assertEqual(pick_next_wallpaper(pl, "a", available), "b")
        self.assertEqual(pick_next_wallpaper(pl, "c", available), "a")
        self.assertEqual(pick_next_wallpaper(pl, "gone", available), "a")
        self.assertIsNone(pick_next_wallpaper(pl, "a", set()))

    def test_random_avoids_repeating_current(self) -> None:
        pl = Playlist(name="Rand", wallpaper_ids=["a", "b"], order="random")
        rng = random.Random(42)
        for _ in range(10):
            self.assertEqual(pick_next_wallpaper(pl, "a", {"a", "b"}, rng=rng), "b")
        self.assertEqual(pick_next_wallpaper(pl, "a", {"a"}, rng=rng), "a")

    def test_upsert_rename_and_delete_update_active_playlists(self) -> None:
        cfg = AppConfig()
        pl = Playlist(name="Night", wallpaper_ids=["1"])
        upsert_playlist(cfg, pl)
        cfg.active_playlists["DP-2"] = "Night"

        renamed = Playlist(name="Evening", wallpaper_ids=["1", "2"])
        upsert_playlist(cfg, renamed, previous_name="Night")
        self.assertIsNone(get_playlist(cfg, "Night"))
        self.assertIsNotNone(get_playlist(cfg, "Evening"))
        self.assertEqual(cfg.active_playlists["DP-2"], "Evening")

        self.assertTrue(delete_playlist(cfg, "Evening"))
        self.assertFalse(delete_playlist(cfg, "Evening"))
        self.assertEqual(cfg.active_playlists, {})

    def test_toggle_wallpaper_in_playlist(self) -> None:
        pl = Playlist(name="Mix", wallpaper_ids=["1"])
        self.assertTrue(toggle_wallpaper_in_playlist(pl, "2"))
        self.assertEqual(pl.wallpaper_ids, ["1", "2"])
        self.assertFalse(toggle_wallpaper_in_playlist(pl, "1"))
        self.assertEqual(pl.wallpaper_ids, ["2"])


if __name__ == "__main__":
    unittest.main()
