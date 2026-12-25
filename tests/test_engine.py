"""Unit tests for engine binary discovery, monitor parsing, and command building."""

from __future__ import annotations

import re
from pathlib import Path
import unittest
from unittest.mock import patch

from we_gui.engine import (
    ENGINE_PROC_PATTERN,
    WallpaperEngineController,
    _detect_via_cosmic_randr,
    parse_pactl_sink_inputs,
)
from we_gui.models import Wallpaper, WallpaperSettings


class CosmicRandrParserTests(unittest.TestCase):
    def test_strips_ansi_codes_and_skips_disabled(self) -> None:
        sample_output = (
            "\x1b[1mDP-2\x1b[0m \x1b[1;32m(enabled)\x1b[0m\x1b[1;33m\n"
            "  Make: LG\n"
            "\x1b[1mDP-3\x1b[0m \x1b[1;32m(enabled)\x1b[0m\x1b[1;33m\n"
            "  Make: Dell\n"
            "\x1b[1mHDMI-1\x1b[0m \x1b[1;31m(disabled)\x1b[0m\n"
        )
        with (
            patch("we_gui.engine.shutil.which", return_value="/usr/bin/cosmic-randr"),
            patch("we_gui.engine.subprocess.check_output", return_value=sample_output),
        ):
            monitors = _detect_via_cosmic_randr()

        self.assertEqual([m.name for m in monitors], ["DP-2", "DP-3"])
        self.assertTrue(monitors[0].is_primary)
        self.assertFalse(monitors[1].is_primary)


class CommandBuilderTests(unittest.TestCase):
    def test_build_multi_command_chains_screen_roots_and_bg(self) -> None:
        wp1 = Wallpaper(id="111", title="One", wallpaper_type="scene", path=Path("/ws/111"))
        wp2 = Wallpaper(id="222", title="Two", wallpaper_type="video", path=Path("/ws/222"))
        controller = WallpaperEngineController()

        with patch.object(WallpaperEngineController, "binary", Path("/usr/local/bin/linux-wallpaperengine")):
            cmd = controller.build_multi_command(
                {"DP-2": wp1, "DP-3": wp2},
                WallpaperSettings(
                    silent=False,
                    volume=75,
                    fps=60,
                    no_fullscreen_pause=True,
                    no_automute=True,
                    scaling="fill",
                ),
            )

        self.assertEqual(
            cmd,
            [
                "/usr/local/bin/linux-wallpaperengine",
                "--volume",
                "75",
                "--noautomute",
                "--fps",
                "60",
                "--no-fullscreen-pause",
                "--screen-root",
                "DP-2",
                "--bg",
                "/ws/111",
                "--scaling",
                "fill",
                "--screen-root",
                "DP-3",
                "--bg",
                "/ws/222",
                "--scaling",
                "fill",
            ],
        )

    def test_build_command_silent_defaults(self) -> None:
        wp = Wallpaper(id="111", title="One", wallpaper_type="scene", path=Path("/ws/111"))
        controller = WallpaperEngineController()

        with patch.object(WallpaperEngineController, "binary", Path("/usr/local/bin/linux-wallpaperengine")):
            cmd = controller.build_command(wp, "DP-2")

        self.assertEqual(
            cmd,
            [
                "/usr/local/bin/linux-wallpaperengine",
                "--silent",
                "--fps",
                "30",
                "--screen-root",
                "DP-2",
                "--bg",
                "/ws/111",
            ],
        )

    def test_engine_proc_pattern_matches_engine_but_not_gui(self) -> None:
        pattern = re.compile(ENGINE_PROC_PATTERN)
        self.assertIsNotNone(
            pattern.search("/home/mustafa/linux-wallpaperengine/build/output/linux-wallpaperengine --silent")
        )
        self.assertIsNotNone(pattern.search("linux-wallpaperengine --fps 30"))
        self.assertIsNone(pattern.search("/home/mustafa/.local/bin/linux-wallpaperengine-gui"))
        self.assertIsNone(pattern.search("/usr/bin/python3 -m we_gui.main"))

    def test_parse_pactl_sink_inputs(self) -> None:
        sample = (
            "Sink Input #42\n"
            "\tProperties:\n"
            '\t\tapplication.process.id = "12345"\n'
            '\t\tapplication.process.binary = "linux-wallpaperengine"\n'
            "Sink Input #99\n"
            "\tProperties:\n"
            '\t\tapplication.process.id = "55555"\n'
            '\t\tapplication.process.binary = "firefox"\n'
        )
        self.assertEqual(parse_pactl_sink_inputs(sample, {12345}), [42])
        self.assertEqual(parse_pactl_sink_inputs(sample, None), [42])


if __name__ == "__main__":
    unittest.main()
