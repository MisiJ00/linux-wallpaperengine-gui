"""Unit tests for atomic session persistence, background autostart, and display overview."""

from __future__ import annotations

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from we_gui.autostart import enable_autostart, restore_last_state
from we_gui.config import get_config_path, load_config, save_config
from we_gui.models import AppConfig, Monitor, Wallpaper
from we_gui.ui.display_overview import format_display_tile_summary, sort_monitors_spatial


class SessionAndAutostartTests(unittest.TestCase):
    def test_atomic_save_and_last_selected_monitor_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {"XDG_CONFIG_HOME": tmp}):
                cfg = AppConfig(
                    active_wallpapers={"DP-2": "111", "DP-3": "222"},
                    last_selected_monitor="DP-3",
                )
                save_config(cfg)
                path = get_config_path()
                self.assertTrue(path.is_file())
                self.assertFalse(path.with_suffix(".json.tmp").exists())
                loaded = load_config()
                self.assertEqual(loaded.last_selected_monitor, "DP-3")
                self.assertEqual(loaded.active_wallpapers, {"DP-2": "111", "DP-3": "222"})

    def test_enable_autostart_background_only_keys(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {"XDG_CONFIG_HOME": tmp}):
                path = enable_autostart("/usr/bin/linux-wallpaperengine-gui --restore")
                content = path.read_text(encoding="utf-8")
                self.assertIn("NoDisplay=true", content)
                self.assertIn("StartupNotify=false", content)
                self.assertIn("X-GNOME-Autostart-Delay=2", content)
                self.assertIn("Exec=/usr/bin/linux-wallpaperengine-gui --restore", content)

    def test_restore_wait_for_displays_retries_until_monitor_appears(self) -> None:
        wp = Wallpaper(id="1", title="Test", wallpaper_type="scene", path=Path("/tmp/1"))
        cfg = AppConfig(active_wallpapers={"DP-2": "1"})
        mock_ctrl = MagicMock()
        mock_ctrl.binary = Path("/usr/local/bin/linux-wallpaperengine")
        mon = Monitor(name="DP-2", width=2560, height=1440)

        with (
            patch("we_gui.autostart.WallpaperEngineController", return_value=mock_ctrl),
            patch("we_gui.autostart.scan_wallpapers", return_value=[wp]),
            patch("we_gui.engine.detect_monitors", side_effect=[[], [], [mon]]) as mock_det,
            patch("we_gui.autostart.time.sleep") as mock_sleep,
        ):
            restored = restore_last_state(cfg, wait_for_displays=True)

        self.assertEqual(restored, 1)
        self.assertEqual(mock_det.call_count, 3)
        self.assertEqual(mock_sleep.call_count, 2)


class DisplayOverviewHelperTests(unittest.TestCase):
    def test_sort_monitors_spatial_orders_left_to_right(self) -> None:
        m_right = Monitor(name="DP-3", x=2560, y=0, width=1920, height=1080)
        m_left = Monitor(name="DP-2", x=0, y=0, width=2560, height=1440)
        m_far_left = Monitor(name="HDMI-1", x=-1920, y=0, width=1920, height=1080)
        ordered = sort_monitors_spatial([m_right, m_left, m_far_left])
        self.assertEqual([m.name for m in ordered], ["HDMI-1", "DP-2", "DP-3"])

    def test_format_display_tile_summary(self) -> None:
        mon = Monitor(name="DP-2", width=2560, height=1440)
        wp = Wallpaper(id="1", title="Cyberpunk Rain", wallpaper_type="scene", path=Path("/tmp/1"))
        self.assertEqual(
            format_display_tile_summary(mon, wp, is_audio_owner=True, span_mode=False),
            ("2560×1440", "Cyberpunk Rain"),
        )
        self.assertEqual(
            format_display_tile_summary(mon, wp, is_audio_owner=False, span_mode=True),
            ("2560×1440", "Span · Cyberpunk Rain"),
        )
        self.assertEqual(
            format_display_tile_summary(Monitor(name="DP-3"), None, is_audio_owner=False, span_mode=False),
            ("", "No wallpaper"),
        )


if __name__ == "__main__":
    unittest.main()
