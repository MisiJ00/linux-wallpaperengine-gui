"""Unit tests for XDG autostart management and last-state restoration."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from we_gui.autostart import (
    AUTOSTART_FILENAME,
    FALLBACK_EXEC_CMD,
    disable_autostart,
    enable_autostart,
    get_autostart_dir,
    get_autostart_file,
    is_autostart_enabled,
    restore_last_state,
    set_autostart,
)
from we_gui.models import AppConfig, Wallpaper, WallpaperSettings


class AutostartDesktopEntryTests(unittest.TestCase):
    def test_paths_respect_xdg_config_home(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {"XDG_CONFIG_HOME": tmp}):
                self.assertEqual(get_autostart_dir(), Path(tmp) / "autostart")
                self.assertEqual(get_autostart_file(), Path(tmp) / "autostart" / AUTOSTART_FILENAME)

    def test_paths_fallback_to_home_dot_config(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = {k: v for k, v in os.environ.items() if k != "XDG_CONFIG_HOME"}
            with (
                patch.dict(os.environ, env, clear=True),
                patch("we_gui.autostart.Path.home", return_value=Path(tmp)),
            ):
                self.assertEqual(get_autostart_dir(), Path(tmp) / ".config" / "autostart")
                self.assertEqual(
                    get_autostart_file(),
                    Path(tmp) / ".config" / "autostart" / AUTOSTART_FILENAME,
                )

    def test_enable_disable_and_set_autostart_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake_home = Path(tmp) / "home"
            fake_xdg = Path(tmp) / "xdg"
            fake_home.mkdir()

            with (
                patch.dict(os.environ, {"XDG_CONFIG_HOME": str(fake_xdg)}),
                patch("we_gui.autostart.Path.home", return_value=fake_home),
            ):
                self.assertFalse(is_autostart_enabled())

                path = enable_autostart()
                self.assertEqual(path, fake_xdg / "autostart" / AUTOSTART_FILENAME)
                self.assertTrue(path.is_file())
                self.assertTrue(is_autostart_enabled())

                content = path.read_text(encoding="utf-8")
                self.assertIn("[Desktop Entry]", content)
                self.assertIn("Type=Application", content)
                self.assertIn("Terminal=false", content)
                self.assertIn("NoDisplay=true", content)
                self.assertIn("Hidden=false", content)
                self.assertIn("X-GNOME-Autostart-enabled=true", content)
                self.assertIn(f"Exec={FALLBACK_EXEC_CMD}", content)

                disable_autostart()
                self.assertFalse(path.exists())
                self.assertFalse(is_autostart_enabled())

                # Disabling again when already absent is a no-op
                disable_autostart()
                self.assertFalse(is_autostart_enabled())

                # set_autostart toggles and returns resulting state
                self.assertTrue(set_autostart(True))
                self.assertTrue(path.is_file())
                self.assertFalse(set_autostart(False))
                self.assertFalse(path.exists())

    def test_set_autostart_uses_portal_when_in_flatpak(self) -> None:
        from we_gui.autostart import is_running_in_flatpak

        with (
            patch("we_gui.autostart.Path.is_file", return_value=True),
        ):
            self.assertTrue(is_running_in_flatpak())

        with (
            patch("we_gui.autostart.is_running_in_flatpak", return_value=True),
            patch("we_gui.autostart._request_portal_background", return_value=True) as mock_portal,
        ):
            self.assertTrue(set_autostart(True))
            mock_portal.assert_called_once_with(True)
            self.assertFalse(set_autostart(False))
            mock_portal.assert_called_with(False)

    def test_enable_autostart_prefers_local_bin_when_installed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake_home = Path(tmp) / "home"
            fake_xdg = Path(tmp) / "xdg"
            local_bin = fake_home / ".local" / "bin" / "linux-wallpaperengine-gui"
            local_bin.parent.mkdir(parents=True)
            local_bin.write_text("#!/bin/sh\n", encoding="utf-8")

            with (
                patch.dict(os.environ, {"XDG_CONFIG_HOME": str(fake_xdg)}),
                patch("we_gui.autostart.Path.home", return_value=fake_home),
            ):
                path = enable_autostart()
                content = path.read_text(encoding="utf-8")
                self.assertIn(f"Exec={local_bin} --restore", content)

    def test_enable_autostart_with_custom_exec_cmd(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {"XDG_CONFIG_HOME": tmp}):
                path = enable_autostart("/opt/custom/we-gui --restore")
                content = path.read_text(encoding="utf-8")
                self.assertIn("Exec=/opt/custom/we-gui --restore", content)

    def test_is_autostart_enabled_respects_hidden_and_gnome_disabled(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {"XDG_CONFIG_HOME": tmp}):
                path = get_autostart_file()
                path.parent.mkdir(parents=True, exist_ok=True)

                path.write_text("[Desktop Entry]\nType=Application\nHidden=true\n", encoding="utf-8")
                self.assertFalse(is_autostart_enabled())

                path.write_text(
                    "[Desktop Entry]\nType=Application\nX-GNOME-Autostart-enabled=false\n",
                    encoding="utf-8",
                )
                self.assertFalse(is_autostart_enabled())


class RestoreLastStateTests(unittest.TestCase):
    def test_returns_zero_when_no_active_wallpapers(self) -> None:
        cfg = AppConfig(active_wallpapers={})
        with patch("we_gui.autostart.WallpaperEngineController") as mock_ctrl_cls:
            restored = restore_last_state(cfg)

        self.assertEqual(restored, 0)
        mock_ctrl_cls.assert_not_called()

    def test_returns_zero_when_engine_binary_missing(self) -> None:
        cfg = AppConfig(active_wallpapers={"DP-2": "111"})
        mock_ctrl = MagicMock()
        mock_ctrl.binary = None

        with (
            patch("we_gui.autostart.WallpaperEngineController", return_value=mock_ctrl),
            patch("we_gui.autostart.scan_wallpapers") as mock_scan,
        ):
            restored = restore_last_state(cfg)

        self.assertEqual(restored, 0)
        mock_scan.assert_not_called()
        mock_ctrl.apply_all.assert_not_called()

    def test_returns_zero_when_saved_wallpapers_no_longer_exist(self) -> None:
        cfg = AppConfig(active_wallpapers={"DP-2": "missing-id"})
        mock_ctrl = MagicMock()
        mock_ctrl.binary = Path("/usr/local/bin/linux-wallpaperengine")

        with (
            patch("we_gui.autostart.WallpaperEngineController", return_value=mock_ctrl),
            patch("we_gui.autostart.scan_wallpapers", return_value=[]),
        ):
            restored = restore_last_state(cfg)

        self.assertEqual(restored, 0)
        mock_ctrl.apply_all.assert_not_called()

    def test_restores_valid_assignments_with_per_monitor_settings_and_audio_monitor(self) -> None:
        wp1 = Wallpaper(id="111", title="One", wallpaper_type="scene", path=Path("/ws/111"))
        wp2 = Wallpaper(id="222", title="Two", wallpaper_type="video", path=Path("/ws/222"))
        default_settings = WallpaperSettings(silent=True, volume=50, fps=30)
        wp1_settings = WallpaperSettings(silent=False, volume=70, fps=60, scaling="fill")

        cfg = AppConfig(
            binary_path="/usr/local/bin/linux-wallpaperengine",
            custom_workshop_dirs=["/custom/ws"],
            active_wallpapers={"DP-2": "111", "DP-3": "222", "HDMI-1": "deleted-id"},
            audio_monitor="DP-2",
            default_settings=default_settings,
            wallpaper_settings={"111": wp1_settings},
        )

        class StubController:
            def __init__(self, configured_binary: str = "") -> None:
                self.configured_binary = configured_binary
                self.binary = Path("/usr/local/bin/linux-wallpaperengine")
                self.calls: list[tuple[dict[str, Wallpaper], WallpaperSettings | None, dict[str, WallpaperSettings] | None, str | None]] = []

            def apply_all(
                self,
                assignments: dict[str, Wallpaper],
                settings: WallpaperSettings | None = None,
                *,
                settings_by_monitor: dict[str, WallpaperSettings] | None = None,
                audio_monitor: str | None = None,
            ) -> list[str]:
                self.calls.append((assignments, settings, settings_by_monitor, audio_monitor))
                return []

        stub = StubController(cfg.binary_path)
        with (
            patch("we_gui.autostart.WallpaperEngineController", return_value=stub),
            patch("we_gui.autostart.scan_wallpapers", return_value=[wp1, wp2]) as mock_scan,
        ):
            restored = restore_last_state(cfg)

        self.assertEqual(restored, 2)
        mock_scan.assert_called_once_with(["/custom/ws"])
        self.assertEqual(len(stub.calls), 1)
        assignments, settings, settings_by_monitor, audio_monitor = stub.calls[0]
        self.assertEqual(assignments, {"DP-2": wp1, "DP-3": wp2})
        self.assertEqual(settings, default_settings)
        self.assertEqual(settings_by_monitor, {"DP-2": wp1_settings, "DP-3": default_settings})
        self.assertEqual(audio_monitor, "DP-2")

    def test_restore_works_with_two_arg_apply_all_signature(self) -> None:
        wp1 = Wallpaper(id="111", title="One", wallpaper_type="scene", path=Path("/ws/111"))
        default_settings = WallpaperSettings(silent=False, volume=40, fps=60)
        cfg = AppConfig(active_wallpapers={"DP-2": "111"}, default_settings=default_settings)

        class LegacyController:
            def __init__(self) -> None:
                self.binary = Path("/usr/local/bin/linux-wallpaperengine")
                self.calls: list[tuple[dict[str, Wallpaper], WallpaperSettings | None]] = []

            def apply_all(
                self,
                assignments: dict[str, Wallpaper],
                settings: WallpaperSettings | None = None,
            ) -> list[str]:
                self.calls.append((assignments, settings))
                return []

        legacy = LegacyController()
        with (
            patch("we_gui.autostart.WallpaperEngineController", return_value=legacy),
            patch("we_gui.autostart.scan_wallpapers", return_value=[wp1]),
        ):
            restored = restore_last_state(cfg)

        self.assertEqual(restored, 1)
        self.assertEqual(legacy.calls, [({"DP-2": wp1}, default_settings)])

    def test_restore_loads_config_when_none_passed(self) -> None:
        wp1 = Wallpaper(id="111", title="One", wallpaper_type="scene", path=Path("/ws/111"))
        cfg = AppConfig(active_wallpapers={"DP-2": "111"})
        mock_ctrl = MagicMock()
        mock_ctrl.binary = Path("/usr/local/bin/linux-wallpaperengine")

        with (
            patch("we_gui.autostart.load_config", return_value=cfg) as mock_load,
            patch("we_gui.autostart.WallpaperEngineController", return_value=mock_ctrl),
            patch("we_gui.autostart.scan_wallpapers", return_value=[wp1]),
        ):
            restored = restore_last_state()

        self.assertEqual(restored, 1)
        mock_load.assert_called_once_with()
        mock_ctrl.apply_all.assert_called_once()

    def test_restore_span_mode_and_fallback_when_missing(self) -> None:
        from we_gui.models import Monitor

        wp = Wallpaper(id="span1", title="Wide", wallpaper_type="scene", path=Path("/tmp/s"))
        cfg = AppConfig(
            span_mode=True,
            span_wallpaper_id="span1",
            audio_monitor="DP-1",
            active_wallpapers={"DP-1": "span1"},
        )
        mons = [
            Monitor(name="DP-1", x=0, y=0, width=1920, height=1080),
            Monitor(name="DP-2", x=1920, y=0, width=1920, height=1080),
        ]
        mock_ctrl = MagicMock()
        mock_ctrl.binary = Path("/usr/local/bin/linux-wallpaperengine")
        with (
            patch("we_gui.autostart.WallpaperEngineController", return_value=mock_ctrl),
            patch("we_gui.autostart.scan_wallpapers", return_value=[wp]),
            patch("we_gui.engine.detect_monitors", return_value=mons),
        ):
            restored = restore_last_state(cfg)
        self.assertEqual(restored, 2)
        mock_ctrl.apply_span.assert_called_once()

        # Deleted span wallpaper falls back cleanly to active_wallpapers / 0
        cfg_missing = AppConfig(span_mode=True, span_wallpaper_id="deleted", active_wallpapers={})
        with (
            patch("we_gui.autostart.WallpaperEngineController", return_value=mock_ctrl),
            patch("we_gui.autostart.scan_wallpapers", return_value=[]),
        ):
            self.assertEqual(restore_last_state(cfg_missing), 0)


if __name__ == "__main__":
    unittest.main()
