"""Unit tests for CLI and D-Bus remote control."""

from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from gi.repository import Gio

from we_gui.models import AppConfig, Playlist, Profile, Wallpaper
from we_gui.remote import (
    REMOTE_INTERFACE,
    REMOTE_XML,
    is_cli_command,
    run_cli_command,
)


class RemoteControlTests(unittest.TestCase):
    def test_dbus_xml_parses_cleanly(self) -> None:
        node = Gio.DBusNodeInfo.new_for_xml(REMOTE_XML)
        self.assertIsNotNone(node.lookup_interface(REMOTE_INTERFACE))

    def test_is_cli_command_classification(self) -> None:
        self.assertFalse(is_cli_command([]))
        self.assertFalse(is_cli_command(["--minimized"]))
        self.assertFalse(is_cli_command(["--restore"]))
        self.assertTrue(is_cli_command(["--help"]))
        self.assertTrue(is_cli_command(["--status", "--json"]))
        self.assertTrue(is_cli_command(["--apply=12345"]))
        self.assertTrue(is_cli_command(["--profile", "Gaming"]))

    def test_help_and_invalid_args(self) -> None:
        rc, out = run_cli_command(["--help"])
        self.assertEqual(rc, 0)
        self.assertIn("--profile", out)

        rc, out = run_cli_command(["--apply"])
        self.assertEqual(rc, 1)
        self.assertIn("Missing value", out)

        rc, out = run_cli_command(["--bogus"])
        self.assertEqual(rc, 1)
        self.assertIn("Unknown option", out)

    def test_dbus_first_dispatch(self) -> None:
        with patch("we_gui.remote._call_dbus", return_value=(True, (True, "Paused via GUI"))):
            rc, out = run_cli_command(["--pause"])
        self.assertEqual(rc, 0)
        self.assertEqual(out, "Paused via GUI")

        payload = json.dumps({"running": True, "paused": False})
        with patch("we_gui.remote._call_dbus", return_value=(True, (payload,))):
            rc, out = run_cli_command(["--status", "--json"])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["running"], True)

    def test_headless_fallback_status_pause_mute_apply_profile_next(self) -> None:
        wp = Wallpaper(id="111", title="Nebula", wallpaper_type="scene", path=Path("/tmp/n"))
        cfg = AppConfig(
            active_wallpapers={"DP-2": "111"},
            audio_monitor="DP-2",
            playlists=[Playlist(name="Mix", wallpaper_ids=["111"])],
            active_playlists={"DP-2": "Mix"},
            profiles=[Profile(name="Work", wallpapers={"DP-2": "111"}, audio_monitor="DP-2")],
        )
        mock_ctrl = MagicMock()
        mock_ctrl.binary = Path("/usr/local/bin/linux-wallpaperengine")
        mock_ctrl.is_running.return_value = True
        mock_ctrl.is_paused.return_value = False
        mock_ctrl.pause_all.return_value = True
        mock_ctrl.resume_all.return_value = True

        with tempfile.TemporaryDirectory() as tmp:
            with (
                patch.dict(os.environ, {"XDG_CONFIG_HOME": tmp}),
                patch("we_gui.remote._call_dbus", return_value=(False, None)),
                patch("we_gui.remote.load_config", return_value=cfg),
                patch("we_gui.remote.save_config"),
                patch("we_gui.remote.WallpaperEngineController", return_value=mock_ctrl),
                patch("we_gui.remote.scan_wallpapers", return_value=[wp]),
                patch("we_gui.remote.detect_monitors", return_value=[]),
            ):
                rc, out = run_cli_command(["--status", "--json"])
                self.assertEqual(rc, 0)
                self.assertEqual(json.loads(out)["active_wallpapers"], {"DP-2": "111"})

                rc, _ = run_cli_command(["--pause"])
                self.assertEqual(rc, 0)
                mock_ctrl.pause_all.assert_called_once()

                rc, _ = run_cli_command(["--mute"])
                self.assertEqual(rc, 0)
                self.assertEqual(cfg.audio_monitor, "")

                rc, _ = run_cli_command(["--apply", "111", "--monitor", "DP-2"])
                self.assertEqual(rc, 0)
                mock_ctrl.apply_monitor.assert_called()

                rc, _ = run_cli_command(["--next"])
                self.assertEqual(rc, 0)

                rc, _ = run_cli_command(["--profile", "Work"])
                self.assertEqual(rc, 0)
                mock_ctrl.apply_all.assert_called()

                rc, _ = run_cli_command(["--next"])
                self.assertEqual(rc, 1)  # Work profile has no active playlists

                rc, _ = run_cli_command(["--profile", "Unknown"])
                self.assertEqual(rc, 1)

                rc, _ = run_cli_command(["--apply", "does-not-exist"])
                self.assertEqual(rc, 1)

    def test_import_cli_and_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "loop.gif"
            src.write_bytes(b"GIF89a;")
            wp = Wallpaper(id="local-loop-1234", title="loop", wallpaper_type="video", path=Path(tmp))
            with patch("we_gui.remote.import_local_media", return_value=wp):
                rc, out = run_cli_command(["--import", str(src)])
            self.assertEqual(rc, 0)
            self.assertIn("Imported loop", out)

        rc, _out = run_cli_command(["--import", "/nonexistent/file.mp4"])
        self.assertEqual(rc, 1)


if __name__ == "__main__":
    unittest.main()
