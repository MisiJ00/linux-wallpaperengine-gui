"""Unit tests for Steam Workshop URL helpers and live directory watcher."""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from gi.repository import Gio

from we_gui.watcher import WorkshopWatcher, build_workshop_urls, open_steam_workshop


class WatcherTests(unittest.TestCase):
    def test_build_workshop_urls_browse_and_item(self) -> None:
        self.assertEqual(
            build_workshop_urls(),
            (
                "steam://url/SteamWorkshopPage/431960",
                "https://steamcommunity.com/app/431960/workshop/",
            ),
        )
        self.assertEqual(
            build_workshop_urls("2849102345"),
            (
                "steam://url/CommunityFilePage/2849102345",
                "https://steamcommunity.com/sharedfiles/filedetails/?id=2849102345",
            ),
        )

    def test_open_steam_workshop_falls_back_to_https(self) -> None:
        launched: list[str] = []

        def fake_launch(uri: str, _ctx: object) -> bool:
            launched.append(uri)
            return uri.startswith("https://")

        with (
            patch("we_gui.watcher.has_steam_installed", return_value=True),
            patch("we_gui.watcher.Gio.AppInfo.launch_default_for_uri", side_effect=fake_launch),
        ):
            self.assertTrue(open_steam_workshop("12345"))

        self.assertEqual(
            launched,
            [
                "steam://url/CommunityFilePage/12345",
                "https://steamcommunity.com/sharedfiles/filedetails/?id=12345",
            ],
        )

    def test_watcher_debounces_and_stops_cleanly(self) -> None:
        callback = MagicMock()
        watcher = WorkshopWatcher(callback, debounce_ms=800)
        fake_monitor = MagicMock()
        fake_file = MagicMock()
        fake_file.monitor_directory.return_value = fake_monitor

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with (
                patch("we_gui.watcher.Gio.File.new_for_path", return_value=fake_file),
                patch("we_gui.watcher.GLib.timeout_add", side_effect=[101, 102]) as mock_add,
                patch("we_gui.watcher.GLib.source_remove") as mock_rm,
            ):
                watcher.start([root])
                watcher._on_file_event(
                    fake_monitor, fake_file, None, Gio.FileMonitorEvent.ATTRIBUTE_CHANGED
                )
                self.assertEqual(mock_add.call_count, 0)

                watcher._on_file_event(
                    fake_monitor, fake_file, None, Gio.FileMonitorEvent.CREATED
                )
                watcher._on_file_event(
                    fake_monitor, fake_file, None, Gio.FileMonitorEvent.CHANGES_DONE_HINT
                )
                self.assertEqual(mock_add.call_count, 2)
                mock_rm.assert_any_call(101)

                watcher._fire_change()
                callback.assert_called_once()

                watcher.stop()
                fake_monitor.cancel.assert_called_once()


if __name__ == "__main__":
    unittest.main()
