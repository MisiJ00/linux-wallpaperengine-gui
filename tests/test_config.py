"""Unit tests for configuration persistence and per-wallpaper settings."""

from __future__ import annotations

import os
import tempfile
import unittest
from unittest.mock import patch

from we_gui.config import load_config, save_config
from we_gui.models import AppConfig, Playlist, Profile, WallpaperSettings


class ConfigTests(unittest.TestCase):
    def test_save_and_load_roundtrip_with_per_wallpaper_settings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {"XDG_CONFIG_HOME": tmp}):
                cfg = AppConfig(
                    active_wallpapers={"DP-2": "111", "DP-3": "222"},
                    audio_monitor="DP-2",
                    default_settings=WallpaperSettings(
                        silent=False,
                        volume=65,
                        fps=60,
                        no_fullscreen_pause=True,
                        no_automute=True,
                        scaling="fill",
                        clamp="repeat",
                        disable_mouse=True,
                        disable_parallax=False,
                        disable_particles=True,
                        no_audio_processing=False,
                    ),
                    wallpaper_settings={
                        "111": WallpaperSettings(
                            silent=False,
                            volume=25,
                            fps=30,
                            no_fullscreen_pause=False,
                            no_automute=False,
                            scaling="fit",
                            clamp="border",
                            disable_mouse=False,
                            disable_parallax=True,
                            disable_particles=False,
                            no_audio_processing=True,
                        )
                    },
                    favorites=["111", "333"],
                    sort_mode="newest",
                    playlists=[
                        Playlist(
                            name="Chill",
                            wallpaper_ids=["111", "222"],
                            interval_minutes=20,
                            order="random",
                        )
                    ],
                    active_playlists={"DP-2": "Chill"},
                    minimize_to_tray=True,
                    profiles=[
                        Profile(
                            name="Gaming",
                            wallpapers={"DP-2": "111"},
                            audio_monitor="DP-2",
                            active_playlists={"DP-2": "Chill"},
                            span_mode=True,
                            span_wallpaper_id="111",
                        )
                    ],
                    active_profile="Gaming",
                    span_mode=True,
                    span_wallpaper_id="111",
                    pause_on_battery=True,
                    pause_on_power_saver=True,
                    pause_on_gamemode=True,
                    pause_apps=["blender", "obs"],
                )
                save_config(cfg)
                loaded = load_config()

        self.assertEqual(loaded.active_wallpapers, {"DP-2": "111", "DP-3": "222"})
        self.assertEqual(loaded.audio_monitor, "DP-2")
        self.assertEqual(loaded.default_settings.volume, 65)
        self.assertEqual(loaded.default_settings.scaling, "fill")
        self.assertEqual(loaded.default_settings.clamp, "repeat")
        self.assertTrue(loaded.default_settings.disable_mouse)
        self.assertTrue(loaded.default_settings.disable_particles)
        self.assertTrue(loaded.default_settings.no_automute)
        self.assertEqual(loaded.effective_settings("111").volume, 25)
        self.assertEqual(loaded.effective_settings("111").scaling, "fit")
        self.assertEqual(loaded.effective_settings("111").clamp, "border")
        self.assertTrue(loaded.effective_settings("111").disable_parallax)
        self.assertTrue(loaded.effective_settings("111").no_audio_processing)
        self.assertFalse(loaded.effective_settings("111").no_automute)
        self.assertEqual(loaded.effective_settings("999").volume, 65)
        self.assertEqual(loaded.favorites, ["111", "333"])
        self.assertEqual(loaded.sort_mode, "newest")
        self.assertEqual(len(loaded.playlists), 1)
        self.assertEqual(loaded.playlists[0].name, "Chill")
        self.assertEqual(loaded.playlists[0].wallpaper_ids, ["111", "222"])
        self.assertEqual(loaded.playlists[0].interval_minutes, 20)
        self.assertEqual(loaded.playlists[0].order, "random")
        self.assertEqual(loaded.active_playlists, {"DP-2": "Chill"})
        self.assertTrue(loaded.minimize_to_tray)
        self.assertEqual(len(loaded.profiles), 1)
        self.assertEqual(loaded.profiles[0].name, "Gaming")
        self.assertTrue(loaded.profiles[0].span_mode)
        self.assertEqual(loaded.profiles[0].span_wallpaper_id, "111")
        self.assertEqual(loaded.active_profile, "Gaming")
        self.assertTrue(loaded.span_mode)
        self.assertEqual(loaded.span_wallpaper_id, "111")
        self.assertTrue(loaded.pause_on_battery)
        self.assertTrue(loaded.pause_on_power_saver)
        self.assertTrue(loaded.pause_on_gamemode)
        self.assertEqual(loaded.pause_apps, ["blender", "obs"])


if __name__ == "__main__":
    unittest.main()
