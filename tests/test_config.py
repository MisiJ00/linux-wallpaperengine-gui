"""Unit tests for configuration persistence and per-wallpaper settings."""

from __future__ import annotations

import os
import tempfile
import unittest
from unittest.mock import patch

from we_gui.config import load_config, save_config
from we_gui.models import AppConfig, WallpaperSettings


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
                    ),
                    wallpaper_settings={
                        "111": WallpaperSettings(
                            silent=False,
                            volume=25,
                            fps=30,
                            no_fullscreen_pause=False,
                            no_automute=False,
                            scaling="fit",
                        )
                    },
                )
                save_config(cfg)
                loaded = load_config()

        self.assertEqual(loaded.active_wallpapers, {"DP-2": "111", "DP-3": "222"})
        self.assertEqual(loaded.audio_monitor, "DP-2")
        self.assertEqual(loaded.default_settings.volume, 65)
        self.assertEqual(loaded.default_settings.scaling, "fill")
        self.assertTrue(loaded.default_settings.no_automute)
        self.assertEqual(loaded.effective_settings("111").volume, 25)
        self.assertEqual(loaded.effective_settings("111").scaling, "fit")
        self.assertFalse(loaded.effective_settings("111").no_automute)
        self.assertEqual(loaded.effective_settings("999").volume, 65)


if __name__ == "__main__":
    unittest.main()
