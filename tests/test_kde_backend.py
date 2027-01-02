"""Tests for KDE Plasma backend, kscreen-doctor parsing, and auto-backend selection."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from we_gui.config import load_config, save_config
from we_gui.engine import (
    WallpaperEngineController,
    _parse_kscreen_doctor_output,
    create_engine_controller,
    resolve_backend,
)
from we_gui.kde_backend import (
    KdePlasmaController,
    KdePluginInfo,
    PLASMA_SHELL_BUS,
    PLASMA_SHELL_IFACE,
    PLASMA_SHELL_PATH,
    build_apply_script,
    build_audio_script,
    build_live_settings_script,
    build_pause_script,
    build_stop_script,
    find_kde_plugin,
    format_kde_wallpaper_source,
    infer_steam_library_path,
    is_kde_plasma_session,
    scaling_to_kde_display_mode,
    settings_to_kde_pause_mode,
)
from we_gui.models import AppConfig, Monitor, Wallpaper, WallpaperSettings


class TestKdeSessionAndPluginDiscovery(unittest.TestCase):
    def test_is_kde_plasma_session(self) -> None:
        self.assertEqual(PLASMA_SHELL_BUS, "org.kde.plasmashell")
        self.assertEqual(PLASMA_SHELL_PATH, "/PlasmaShell")
        self.assertEqual(PLASMA_SHELL_IFACE, "org.kde.PlasmaShell")
        self.assertTrue(is_kde_plasma_session({"XDG_CURRENT_DESKTOP": "KDE"}))
        self.assertTrue(is_kde_plasma_session({"XDG_CURRENT_DESKTOP": "plasma:KDE"}))
        self.assertTrue(is_kde_plasma_session({"KDE_FULL_SESSION": "true"}))
        self.assertTrue(is_kde_plasma_session({"DESKTOP_SESSION": "plasma"}))
        self.assertFalse(is_kde_plasma_session({"XDG_CURRENT_DESKTOP": "COSMIC"}))
        self.assertFalse(is_kde_plasma_session({}))

    def test_find_kde_plugin_reads_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            plugin_dir = root / "com.github.captsilver.wallpaperEngineKde"
            (plugin_dir / "contents" / "ui").mkdir(parents=True)
            (plugin_dir / "contents" / "ui" / "main.qml").write_text("// qml", encoding="utf-8")
            (plugin_dir / "metadata.json").write_text(
                json.dumps(
                    {
                        "KPlugin": {
                            "Id": "com.github.captsilver.wallpaperEngineKde",
                            "Version": "1.6.0",
                        }
                    }
                ),
                encoding="utf-8",
            )
            info = find_kde_plugin([root])
            self.assertIsNotNone(info)
            assert info is not None
            self.assertEqual(info.plugin_id, "com.github.captsilver.wallpaperEngineKde")
            self.assertEqual(info.version, "1.6.0")
            self.assertEqual(info.dbus_service, "com.github.captsilver.WallpaperEngine")

    def test_find_kde_plugin_returns_none_when_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(find_kde_plugin([Path(tmp)]))

    def test_resolve_backend_auto_logic(self) -> None:
        fake_plugin = KdePluginInfo(
            plugin_id="com.github.captsilver.wallpaperEngineKde",
            path=Path("/usr/share/plasma/wallpapers/com.github.captsilver.wallpaperEngineKde"),
        )
        with (
            patch("we_gui.kde_backend.is_kde_plasma_session", return_value=True),
            patch("we_gui.kde_backend.find_kde_plugin", return_value=fake_plugin),
        ):
            self.assertEqual(resolve_backend("auto"), "kde-plugin")
            self.assertEqual(resolve_backend("cli"), "cli")

        with (
            patch("we_gui.kde_backend.is_kde_plasma_session", return_value=True),
            patch("we_gui.kde_backend.find_kde_plugin", return_value=None),
            patch("we_gui.engine.find_engine_binary", return_value=Path("/usr/local/bin/linux-wallpaperengine")),
        ):
            self.assertEqual(resolve_backend("auto"), "cli")

        with (
            patch("we_gui.kde_backend.is_kde_plasma_session", return_value=True),
            patch("we_gui.kde_backend.find_kde_plugin", return_value=None),
            patch("we_gui.engine.find_engine_binary", return_value=None),
        ):
            self.assertEqual(resolve_backend("auto"), "kde-plugin")

        with patch("we_gui.kde_backend.is_kde_plasma_session", return_value=False):
            self.assertEqual(resolve_backend("auto"), "cli")
            self.assertEqual(resolve_backend("kde-plugin"), "kde-plugin")

    def test_create_engine_controller_selects_expected_class(self) -> None:
        fake_plugin = KdePluginInfo(
            plugin_id="com.github.captsilver.wallpaperEngineKde",
            path=Path("/usr/share/plasma/wallpapers/com.github.captsilver.wallpaperEngineKde"),
        )
        with (
            patch("we_gui.kde_backend.is_kde_plasma_session", return_value=True),
            patch("we_gui.kde_backend.find_kde_plugin", return_value=fake_plugin),
        ):
            ctrl = create_engine_controller(backend="auto")
            self.assertIsInstance(ctrl, KdePlasmaController)

        with patch("we_gui.kde_backend.is_kde_plasma_session", return_value=False):
            ctrl = create_engine_controller(backend="auto")
            self.assertIsInstance(ctrl, WallpaperEngineController)


class TestKscreenDoctorParsing(unittest.TestCase):
    def test_parse_kscreen_doctor_output_with_ansi_and_disabled(self) -> None:
        sample = (
            "\x1b[01;32mOutput: \x1b[0;0m1 DP-2 1111-2222\n"
            "\tenabled\n"
            "\tconnected\n"
            "\tpriority 2\n"
            "\tGeometry: 1920,0 2560x1440\n"
            "\x1b[01;32mOutput: \x1b[0;0m2 HDMI-A-1 3333-4444\n"
            "\tdisabled\n"
            "\tconnected\n"
            "\tGeometry: 0,0 1920x1080\n"
            "\x1b[01;32mOutput: \x1b[0;0m3 DP-3 5555-6666\n"
            "\tenabled\n"
            "\tconnected\n"
            "\tpriority 1\n"
            "\tGeometry: 0,0 1920x1080\n"
        )
        monitors = _parse_kscreen_doctor_output(sample)
        self.assertEqual(len(monitors), 2)
        self.assertEqual(monitors[0], Monitor("DP-2", "", False, 1920, 0, 2560, 1440))
        self.assertEqual(monitors[1], Monitor("DP-3", "", True, 0, 0, 1920, 1080))


class TestKdeWallpaperFormattingAndController(unittest.TestCase):
    def test_format_kde_wallpaper_source_and_steam_library(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            steam_root = Path(tmp) / "Steam"
            wp_dir = steam_root / "steamapps" / "workshop" / "content" / "431960" / "123456"
            wp_dir.mkdir(parents=True)
            (wp_dir / "project.json").write_text(
                json.dumps({"title": "Neon", "file": "scene.pkg", "type": "Scene"}),
                encoding="utf-8",
            )
            wp = Wallpaper(id="123456", title="Neon", wallpaper_type="scene", path=wp_dir)
            source, wid = format_kde_wallpaper_source(wp)
            self.assertEqual(source, f"{wp_dir / 'scene.pkg'}+scene")
            self.assertEqual(wid, "123456")
            self.assertEqual(infer_steam_library_path(wp_dir), str(steam_root))

    def test_mappings_and_script_builders(self) -> None:
        self.assertEqual(scaling_to_kde_display_mode("fit"), 0)
        self.assertEqual(scaling_to_kde_display_mode("fill"), 1)
        self.assertEqual(scaling_to_kde_display_mode("stretch"), 2)
        self.assertEqual(settings_to_kde_pause_mode(WallpaperSettings(no_fullscreen_pause=False)), 5)
        self.assertEqual(settings_to_kde_pause_mode(WallpaperSettings(no_fullscreen_pause=True)), 0)

        settings = WallpaperSettings(fps=60, scaling="stretch", disable_mouse=True, volume=75, silent=False)
        script = build_apply_script(
            "com.github.captsilver.wallpaperEngineKde",
            0,
            Monitor("DP-2", "", True, 0, 0, 2560, 1440),
            "/tmp/scene.pkg+scene",
            "999",
            "/home/user/.local/share/Steam",
            settings,
            effective_silent=False,
            effective_volume=75,
        )
        self.assertIn("com.github.captsilver.wallpaperEngineKde", script)
        self.assertIn("'Fps', 60", script)
        self.assertIn("'DisplayMode', 2", script)
        self.assertIn("'MuteAudio', false", script)
        self.assertIn("'Volume', 75", script)
        self.assertIn("'MouseInput', false", script)

        self.assertIn("'UserPaused', true", build_pause_script("pid", True))
        self.assertIn("org.kde.image", build_stop_script("pid"))
        self.assertIn("'MuteAudio', true", build_audio_script("pid", 0, None, silent=True, volume=50))
        self.assertIn("'Fps', 60", build_live_settings_script("pid", 0, None, settings, fields={"fps"}))

    def test_controller_apply_audio_pause_stop(self) -> None:
        executed: list[str] = []
        plugin = KdePluginInfo(
            plugin_id="com.github.captsilver.wallpaperEngineKde",
            path=Path("/usr/share/plasma/wallpapers/com.github.captsilver.wallpaperEngineKde"),
        )
        monitors = [
            Monitor("DP-2", "", True, 0, 0, 2560, 1440),
            Monitor("DP-3", "", False, 2560, 0, 1920, 1080),
        ]
        ctrl = KdePlasmaController(
            plugin_info=plugin,
            script_runner=lambda s: (executed.append(s), True)[1],
            monitor_provider=lambda: monitors,
        )

        with tempfile.TemporaryDirectory() as tmp:
            wp_dir = Path(tmp) / "42"
            wp_dir.mkdir()
            (wp_dir / "project.json").write_text(json.dumps({"file": "bg.mp4", "type": "video"}), encoding="utf-8")
            wp = Wallpaper(id="42", title="Clip", wallpaper_type="video", path=wp_dir)

            ctrl.apply_monitor("DP-2", wp, WallpaperSettings(silent=False, volume=40), allow_audio=True)
            self.assertTrue(ctrl.is_running())
            self.assertIn("'Volume', 40", executed[-1])

            self.assertTrue(ctrl.set_live_audio_routing("DP-3", {"DP-2": 40, "DP-3": 80}))
            self.assertTrue(ctrl.pause_all())
            self.assertTrue(ctrl.is_paused())
            self.assertTrue(ctrl.resume_all())
            self.assertFalse(ctrl.is_paused())

            ctrl.stop()
            self.assertFalse(ctrl.is_running())
            self.assertIn("org.kde.image", executed[-1])

    def test_config_persists_backend_preference(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict("os.environ", {"XDG_CONFIG_HOME": tmp}):
                cfg = AppConfig(backend="kde-plugin")
                save_config(cfg)
                loaded = load_config()
                self.assertEqual(loaded.backend, "kde-plugin")


if __name__ == "__main__":
    unittest.main()
