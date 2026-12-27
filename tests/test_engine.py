"""Unit tests for engine binary discovery, monitor parsing, and command building."""

from __future__ import annotations

import os
import re
import socket
import subprocess
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from we_gui.engine import (
    ENGINE_PROC_PATTERN,
    LIVE_AUDIO_LAUNCH_VOLUME,
    WallpaperEngineController,
    _detect_via_cosmic_randr,
    _detect_via_gdk,
    detect_monitors,
    format_live_settings_message,
    parse_engine_launch_audio,
    parse_pactl_clients,
    parse_pactl_sink_inputs,
)
from we_gui.models import Monitor, Wallpaper, WallpaperSettings


SAMPLE_NATIVE_PW_CLIENTS = (
    "Client #1473\n"
    "\tDriver: PipeWire\n"
    "\tOwner Module: 2\n"
    "\tProperties:\n"
    '\t\tpipewire.protocol = "protocol-native"\n'
    '\t\tpipewire.sec.pid = "85280"\n'
    '\t\tobject.id = "135"\n'
    '\t\tapplication.name = "linux-wallpaper"\n'
    '\t\tapplication.process.binary = "linux-wallpaperengine"\n'
    '\t\tapplication.process.id = "85280"\n'
    "Client #1474\n"
    "\tDriver: PipeWire\n"
    "\tOwner Module: 2\n"
    "\tProperties:\n"
    '\t\tpipewire.protocol = "protocol-native"\n'
    '\t\tpipewire.sec.pid = "85280"\n'
    '\t\tobject.id = "128"\n'
    '\t\tapplication.name = "linux-wallpaper"\n'
    "Client #1480\n"
    "\tDriver: PipeWire\n"
    "\tOwner Module: 2\n"
    "\tProperties:\n"
    '\t\tpipewire.protocol = "protocol-native"\n'
    '\t\tpipewire.sec.pid = "90002"\n'
    '\t\tobject.id = "140"\n'
    '\t\tapplication.name = "linux-wallpaper"\n'
)

SAMPLE_NATIVE_PW_SINK_INPUTS = (
    "Sink Input #1466\n"
    "\tDriver: PipeWire\n"
    "\tOwner Module: n/a\n"
    "\tClient: 1474\n"
    "\tProperties:\n"
    '\t\tapplication.name = "linux-wallpaper"\n'
    '\t\tnode.name = "linux-wallpaper"\n'
    '\t\tmedia.role = "game"\n'
    '\t\tclient.id = "128"\n'
    '\t\tobject.id = "143"\n'
    "Sink Input #1467\n"
    "\tDriver: PipeWire\n"
    "\tOwner Module: n/a\n"
    "\tClient: 9999\n"
    "\tProperties:\n"
    '\t\tapplication.name = "linux-wallpaper"\n'
    '\t\tnode.name = "linux-wallpaper"\n'
    '\t\tclient.id = "140"\n'
    '\t\tobject.id = "144"\n'
    "Sink Input #1499\n"
    "\tDriver: PipeWire\n"
    "\tOwner Module: n/a\n"
    "\tClient: 1450\n"
    "\tProperties:\n"
    '\t\tapplication.process.id = "993"\n'
    '\t\tapplication.process.binary = "vivaldi"\n'
    '\t\tapplication.name = "Vivaldi"\n'
)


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


class GdkMonitorDetectionTests(unittest.TestCase):
    def test_returns_empty_without_display_env(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(_detect_via_gdk(), [])

    def test_parses_gdk_monitors_with_geometry(self) -> None:
        geom0 = MagicMock(x=0, y=0, width=2560, height=1440)
        mon0 = MagicMock()
        mon0.get_connector.return_value = "DP-2"
        mon0.get_description.return_value = "LG UltraGear"
        mon0.get_model.return_value = "27GP850"
        mon0.get_geometry.return_value = geom0

        geom1 = MagicMock(x=2560, y=0, width=1920, height=1080)
        mon1 = MagicMock()
        mon1.get_connector.return_value = ""
        mon1.get_description.return_value = None
        mon1.get_model.return_value = "Dell U2419H"
        mon1.get_geometry.return_value = geom1

        model = MagicMock()
        model.get_n_items.return_value = 2
        model.get_item.side_effect = [mon0, mon1]

        display = MagicMock()
        display.get_monitors.return_value = model

        fake_gdk = MagicMock()
        fake_gdk.Display.get_default.return_value = display

        with (
            patch.dict(os.environ, {"WAYLAND_DISPLAY": "wayland-1"}, clear=True),
            patch("gi.require_version"),
            patch.dict("sys.modules", {"gi.repository": MagicMock(Gdk=fake_gdk)}),
        ):
            monitors = _detect_via_gdk()

        self.assertEqual(
            monitors,
            [
                Monitor(
                    name="DP-2",
                    description="LG UltraGear",
                    is_primary=True,
                    x=0,
                    y=0,
                    width=2560,
                    height=1440,
                ),
                Monitor(
                    name="Display-2",
                    description="Dell U2419H",
                    is_primary=False,
                    x=2560,
                    y=0,
                    width=1920,
                    height=1080,
                ),
            ],
        )

    def test_detect_monitors_falls_back_to_gdk_before_drm(self) -> None:
        expected = [Monitor(name="DP-1", is_primary=True, width=1920, height=1080)]
        with (
            patch("we_gui.engine._detect_via_cosmic_randr", return_value=[]),
            patch("we_gui.engine._detect_via_wlr_randr", return_value=[]),
            patch("we_gui.engine._detect_via_xrandr", return_value=[]),
            patch("we_gui.engine._detect_via_gdk", return_value=expected) as mock_gdk,
            patch("we_gui.engine._detect_via_drm") as mock_drm,
        ):
            result = detect_monitors()

        self.assertEqual(result, expected)
        mock_gdk.assert_called_once()
        mock_drm.assert_not_called()


class CommandBuilderTests(unittest.TestCase):
    def test_build_multi_command_chains_screen_roots_and_bg(self) -> None:
        wp1 = Wallpaper(id="111", title="One", wallpaper_type="scene", path=Path("/ws/111"))
        wp2 = Wallpaper(id="222", title="Two", wallpaper_type="video", path=Path("/ws/222"))
        controller = WallpaperEngineController()

        with (
            patch.object(WallpaperEngineController, "binary", Path("/usr/local/bin/linux-wallpaperengine")),
            patch("we_gui.engine._supports_layer_flag", return_value=False),
        ):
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

        with (
            patch.object(WallpaperEngineController, "binary", Path("/usr/local/bin/linux-wallpaperengine")),
            patch("we_gui.engine._supports_layer_flag", return_value=False),
        ):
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

    def test_build_command_includes_set_property_flags(self) -> None:
        wp = Wallpaper(id="111", title="One", wallpaper_type="scene", path=Path("/ws/111"))
        controller = WallpaperEngineController()
        cfg = WallpaperSettings(silent=True, properties={"glow": "1", "speed": "1.5"})
        with patch.object(WallpaperEngineController, "binary", Path("/usr/local/bin/linux-wallpaperengine")):
            cmd = controller.build_command(wp, "DP-2", cfg)

        self.assertIn("--set-property", cmd)
        self.assertEqual(
            cmd[-4:],
            ["--set-property", "glow=1", "--set-property", "speed=1.5"],
        )

    def test_build_command_includes_wayland_layer_when_supported(self) -> None:
        wp = Wallpaper(id="111", title="One", wallpaper_type="scene", path=Path("/ws/111"))
        controller = WallpaperEngineController()
        with (
            patch.object(WallpaperEngineController, "binary", Path("/usr/local/bin/linux-wallpaperengine")),
            patch("we_gui.engine._supports_layer_flag", return_value=True),
        ):
            cmd_bg = controller.build_command(wp, "DP-2")
            controller.wayland_layer = "bottom"
            cmd_bottom = controller.build_command(wp, "DP-2")

        self.assertEqual(cmd_bg[1:3], ["--layer", "background"])
        self.assertEqual(cmd_bottom[1:3], ["--layer", "bottom"])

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
        self.assertEqual(parse_pactl_sink_inputs(sample, {99999}), [])
        self.assertEqual(parse_pactl_sink_inputs(sample, None), [42])

    def test_parse_pactl_native_pipewire_via_clients(self) -> None:
        client_pids, pw_client_pids = parse_pactl_clients(SAMPLE_NATIVE_PW_CLIENTS)
        self.assertEqual(client_pids[1474], 85280)
        self.assertEqual(pw_client_pids[128], 85280)
        self.assertEqual(pw_client_pids[140], 90002)

        # Matched via Client: header even without application.process.id on sink-input
        self.assertEqual(
            parse_pactl_sink_inputs(
                SAMPLE_NATIVE_PW_SINK_INPUTS,
                {85280},
                client_pids=client_pids,
                pw_client_pids=pw_client_pids,
            ),
            [1466],
        )
        # Matched via PipeWire client.id property even when Client: serial differs
        self.assertEqual(
            parse_pactl_sink_inputs(
                SAMPLE_NATIVE_PW_SINK_INPUTS,
                {90002},
                client_pids=client_pids,
                pw_client_pids=pw_client_pids,
            ),
            [1467],
        )
        # Unrelated target PID must not match engine name fallback
        self.assertEqual(
            parse_pactl_sink_inputs(
                SAMPLE_NATIVE_PW_SINK_INPUTS,
                {11111},
                client_pids=client_pids,
                pw_client_pids=pw_client_pids,
            ),
            [],
        )
        # When target_pids is None, matches truncated 15-char comm name but not Vivaldi
        self.assertEqual(
            parse_pactl_sink_inputs(SAMPLE_NATIVE_PW_SINK_INPUTS, None),
            [1466, 1467],
        )

    def test_parse_engine_launch_audio(self) -> None:
        self.assertEqual(
            parse_engine_launch_audio(["linux-wallpaperengine", "--silent", "--fps", "30"]),
            (True, 0),
        )
        self.assertEqual(
            parse_engine_launch_audio(["linux-wallpaperengine", "-s"]),
            (True, 0),
        )
        self.assertEqual(
            parse_engine_launch_audio(["linux-wallpaperengine", "--volume", "100"]),
            (False, 100),
        )
        self.assertEqual(
            parse_engine_launch_audio(["linux-wallpaperengine", "--volume=18"]),
            (False, 18),
        )
        self.assertEqual(
            parse_engine_launch_audio(["linux-wallpaperengine", "-v", "0"]),
            (True, 0),
        )
        self.assertEqual(
            parse_engine_launch_audio(["linux-wallpaperengine", "--screen-root", "DP-2", "--bg", "1"]),
            (False, 15),
        )

    def test_get_monitor_pids_avoids_prefix_collision(self) -> None:
        controller = WallpaperEngineController()
        pgrep_out = (
            "101 /usr/local/bin/linux-wallpaperengine --volume 100 --screen-root DP-1 --bg /a\n"
            "202 /usr/local/bin/linux-wallpaperengine --volume 100 --screen-root DP-10 --bg /b\n"
        )
        with patch(
            "we_gui.engine.subprocess.run",
            return_value=subprocess.CompletedProcess(["pgrep"], 0, stdout=pgrep_out, stderr=""),
        ):
            self.assertEqual(controller.get_monitor_pids("DP-1"), [101])
            self.assertEqual(controller.get_monitor_pids("DP-10"), [202])


class LiveAudioControllerTests(unittest.TestCase):
    def _fake_pactl_check_output(self, cmd: list[str], **_kwargs: object) -> str:
        if cmd == ["pactl", "list", "clients"]:
            return SAMPLE_NATIVE_PW_CLIENTS
        if cmd == ["pactl", "list", "sink-inputs"]:
            return SAMPLE_NATIVE_PW_SINK_INPUTS
        raise AssertionError(f"Unexpected check_output command: {cmd}")

    def test_set_live_audio_matches_native_pipewire_and_sets_volume_before_unmute(self) -> None:
        controller = WallpaperEngineController()
        controller._audio_monitor = "DP-2"
        pgrep_out = (
            "85280 /usr/local/bin/linux-wallpaperengine --volume 100 --screen-root DP-2 --bg /a\n"
            "90002 /usr/local/bin/linux-wallpaperengine --volume 100 --screen-root DP-3 --bg /b\n"
        )
        run_calls: list[list[str]] = []

        def fake_run(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
            if cmd[0] == "pgrep":
                return subprocess.CompletedProcess(cmd, 0, stdout=pgrep_out, stderr="")
            run_calls.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

        with (
            patch("we_gui.engine.shutil.which", return_value="/usr/bin/pactl"),
            patch("we_gui.engine.subprocess.run", side_effect=fake_run),
            patch("we_gui.engine.subprocess.check_output", side_effect=self._fake_pactl_check_output),
            patch("we_gui.engine._read_pid_cmdline", return_value=["linux-wallpaperengine", "--volume", "100"]),
        ):
            ok = controller.set_live_audio(False, 35)

        self.assertTrue(ok)
        self.assertEqual(
            run_calls,
            [
                ["pactl", "set-sink-input-volume", "1466", "35%"],
                ["pactl", "set-sink-input-mute", "1466", "0"],
            ],
        )

    def test_set_live_audio_mute_zeroes_volume_for_automute_detector(self) -> None:
        controller = WallpaperEngineController()
        controller._audio_monitor = "DP-2"
        pgrep_out = "85280 /usr/local/bin/linux-wallpaperengine --volume 100 --screen-root DP-2 --bg /a\n"
        run_calls: list[list[str]] = []

        def fake_run(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
            if cmd[0] == "pgrep":
                return subprocess.CompletedProcess(cmd, 0, stdout=pgrep_out, stderr="")
            run_calls.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

        with (
            patch("we_gui.engine.shutil.which", return_value="/usr/bin/pactl"),
            patch("we_gui.engine.subprocess.run", side_effect=fake_run),
            patch("we_gui.engine.subprocess.check_output", side_effect=self._fake_pactl_check_output),
            patch("we_gui.engine._read_pid_cmdline", return_value=["linux-wallpaperengine", "--volume", "100"]),
        ):
            ok = controller.set_live_audio(True, 0)

        self.assertTrue(ok)
        self.assertEqual(
            run_calls,
            [
                ["pactl", "set-sink-input-mute", "1466", "1"],
                ["pactl", "set-sink-input-volume", "1466", "0%"],
            ],
        )

    def test_set_live_audio_refuses_unmute_on_silent_process_but_allows_mute(self) -> None:
        controller = WallpaperEngineController()
        pgrep_out = "85280 /usr/local/bin/linux-wallpaperengine --silent --screen-root DP-2 --bg /a\n"

        with (
            patch("we_gui.engine.shutil.which", return_value="/usr/bin/pactl"),
            patch(
                "we_gui.engine.subprocess.run",
                return_value=subprocess.CompletedProcess(["pgrep"], 0, stdout=pgrep_out, stderr=""),
            ),
            patch("we_gui.engine._read_pid_cmdline", return_value=["linux-wallpaperengine", "--silent"]),
        ):
            self.assertFalse(controller.set_live_audio(False, 50, monitor="DP-2"))
            self.assertTrue(controller.set_live_audio(True, 0, monitor="DP-2"))

    def test_set_live_audio_refuses_unmute_without_owner_when_multiple_running(self) -> None:
        controller = WallpaperEngineController()
        with (
            patch("we_gui.engine.shutil.which", return_value="/usr/bin/pactl"),
            patch.object(controller, "get_running_pids", return_value=[85280, 90002]),
        ):
            self.assertFalse(controller.set_live_audio(False, 50))

    def test_set_live_audio_routing_switches_owner_without_restart(self) -> None:
        controller = WallpaperEngineController()
        pgrep_out = (
            "85280 /usr/local/bin/linux-wallpaperengine --volume 100 --screen-root DP-2 --bg /a\n"
            "90002 /usr/local/bin/linux-wallpaperengine --volume 100 --screen-root DP-3 --bg /b\n"
        )
        run_calls: list[list[str]] = []

        def fake_run(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
            if cmd[0] == "pgrep":
                return subprocess.CompletedProcess(cmd, 0, stdout=pgrep_out, stderr="")
            run_calls.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

        with (
            patch("we_gui.engine.shutil.which", return_value="/usr/bin/pactl"),
            patch("we_gui.engine.subprocess.run", side_effect=fake_run),
            patch("we_gui.engine.subprocess.check_output", side_effect=self._fake_pactl_check_output),
            patch("we_gui.engine._read_pid_cmdline", return_value=["linux-wallpaperengine", "--volume", "100"]),
        ):
            ok = controller.set_live_audio_routing("DP-3", {"DP-2": 40, "DP-3": 17})

        self.assertTrue(ok)
        self.assertEqual(controller._audio_monitor, "DP-3")
        self.assertEqual(
            run_calls,
            [
                ["pactl", "set-sink-input-mute", "1466", "1"],
                ["pactl", "set-sink-input-volume", "1466", "0%"],
                ["pactl", "set-sink-input-volume", "1467", "17%"],
                ["pactl", "set-sink-input-mute", "1467", "0"],
            ],
        )

    def test_set_live_audio_routing_atomic_when_target_launched_silent(self) -> None:
        controller = WallpaperEngineController()
        controller._audio_monitor = "DP-2"
        pgrep_out = (
            "85280 /usr/local/bin/linux-wallpaperengine --volume 100 --screen-root DP-2 --bg /a\n"
            "90002 /usr/local/bin/linux-wallpaperengine --silent --screen-root DP-3 --bg /b\n"
        )
        run_calls: list[list[str]] = []

        def fake_run(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
            if cmd[0] == "pgrep":
                return subprocess.CompletedProcess(cmd, 0, stdout=pgrep_out, stderr="")
            run_calls.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

        def fake_cmdline(pid: int) -> list[str]:
            return (
                ["linux-wallpaperengine", "--volume", "100"]
                if pid == 85280
                else ["linux-wallpaperengine", "--silent"]
            )

        with (
            patch("we_gui.engine.shutil.which", return_value="/usr/bin/pactl"),
            patch("we_gui.engine.subprocess.run", side_effect=fake_run),
            patch("we_gui.engine._read_pid_cmdline", side_effect=fake_cmdline),
        ):
            ok = controller.set_live_audio_routing("DP-3", {"DP-2": 40, "DP-3": 17})

        self.assertFalse(ok)
        self.assertEqual(controller._audio_monitor, "DP-2")
        self.assertEqual(run_calls, [])

    def test_apply_all_launches_live_audio_when_pactl_present_and_silent_without(self) -> None:
        wp1 = Wallpaper(id="111", title="One", wallpaper_type="scene", path=Path("/ws/111"))
        wp2 = Wallpaper(id="222", title="Two", wallpaper_type="scene", path=Path("/ws/222"))

        with tempfile.TemporaryDirectory() as tmpdir:
            # With pactl: launches both with --volume 100 (no --silent) and mutes DP-3 via pactl
            controller = WallpaperEngineController()
            spawned_cmds: list[list[str]] = []
            pactl_calls: list[list[str]] = []
            pids = iter([85280, 90002])

            def fake_popen(cmd: list[str], **_kwargs: object) -> MagicMock:
                spawned_cmds.append(cmd)
                proc = MagicMock()
                proc.pid = next(pids)
                proc.poll.return_value = None
                return proc

            def fake_run(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
                if cmd[0] == "pactl":
                    pactl_calls.append(cmd)
                return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

            with (
                patch("we_gui.engine.get_config_dir", return_value=Path(tmpdir)),
                patch.object(WallpaperEngineController, "binary", Path("/usr/local/bin/linux-wallpaperengine")),
                patch("we_gui.engine.shutil.which", return_value="/usr/bin/pactl"),
                patch("we_gui.engine.subprocess.Popen", side_effect=fake_popen),
                patch("we_gui.engine.subprocess.run", side_effect=fake_run),
                patch("we_gui.engine.subprocess.check_output", side_effect=self._fake_pactl_check_output),
                patch("we_gui.engine._read_pid_cmdline", return_value=["linux-wallpaperengine", "--volume", "100"]),
                patch("we_gui.engine.time.sleep"),
                patch("we_gui.engine.time.monotonic", side_effect=[0.0, 1.0]),
            ):
                controller.apply_all(
                    {"DP-2": wp1, "DP-3": wp2},
                    settings_by_monitor={
                        "DP-2": WallpaperSettings(silent=False, volume=22),
                        "DP-3": WallpaperSettings(silent=False, volume=45),
                    },
                    audio_monitor="DP-2",
                )

            self.assertEqual(len(spawned_cmds), 2)
            for cmd in spawned_cmds:
                self.assertNotIn("--silent", cmd)
                self.assertIn("--volume", cmd)
                self.assertEqual(cmd[cmd.index("--volume") + 1], str(LIVE_AUDIO_LAUNCH_VOLUME))
            self.assertEqual(
                pactl_calls,
                [
                    ["pactl", "set-sink-input-volume", "1466", "22%"],
                    ["pactl", "set-sink-input-mute", "1466", "0"],
                    ["pactl", "set-sink-input-mute", "1467", "1"],
                    ["pactl", "set-sink-input-volume", "1467", "0%"],
                ],
            )

            # Without pactl: falls back to --silent on non-audio monitor
            controller_no_pa = WallpaperEngineController()
            spawned_no_pa: list[list[str]] = []

            def fake_popen_no_pa(cmd: list[str], **_kwargs: object) -> MagicMock:
                spawned_no_pa.append(cmd)
                proc = MagicMock()
                proc.pid = 70001
                proc.poll.return_value = None
                return proc

            with (
                patch("we_gui.engine.get_config_dir", return_value=Path(tmpdir)),
                patch.object(WallpaperEngineController, "binary", Path("/usr/local/bin/linux-wallpaperengine")),
                patch("we_gui.engine.shutil.which", return_value=None),
                patch("we_gui.engine.subprocess.Popen", side_effect=fake_popen_no_pa),
                patch("we_gui.engine.subprocess.run", return_value=subprocess.CompletedProcess(["pgrep"], 1, "", "")),
                patch("we_gui.engine.time.sleep"),
            ):
                controller_no_pa.apply_monitor(
                    "DP-3",
                    wp2,
                    WallpaperSettings(silent=False, volume=45),
                    allow_audio=False,
                )

            self.assertIn("--silent", spawned_no_pa[0])


class LiveSettingsSocketTests(unittest.TestCase):
    def test_format_live_settings_message(self) -> None:
        cfg = WallpaperSettings(fps=60, scaling="fit", no_fullscreen_pause=True, no_automute=False)
        self.assertEqual(
            format_live_settings_message(cfg),
            b"fps=60\nscaling=fit\npause_on_fullscreen=0\nautomute=1\n",
        )
        self.assertEqual(format_live_settings_message(cfg, fields={"fps"}), b"fps=60\n")
        self.assertEqual(
            format_live_settings_message(cfg, fields={"scaling", "automute"}),
            b"scaling=fit\nautomute=1\n",
        )
        self.assertEqual(format_live_settings_message(cfg, fields=set()), b"")

    def test_send_live_settings_delivers_datagram_only_to_target_monitor(self) -> None:
        controller = WallpaperEngineController()
        pgrep_out = (
            "41001 /usr/local/bin/linux-wallpaperengine --volume 100 --screen-root DP-2 --bg /a\n"
            "41002 /usr/local/bin/linux-wallpaperengine --volume 100 --screen-root DP-3 --bg /b\n"
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            sock_dp2 = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
            sock_dp3 = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
            try:
                sock_dp2.bind(os.path.join(tmpdir, "linux-wallpaperengine-41001.sock"))
                sock_dp3.bind(os.path.join(tmpdir, "linux-wallpaperengine-41002.sock"))
                sock_dp2.settimeout(1.0)
                sock_dp3.settimeout(0.05)

                with (
                    patch.dict(os.environ, {"XDG_RUNTIME_DIR": tmpdir}),
                    patch(
                        "we_gui.engine.subprocess.run",
                        return_value=subprocess.CompletedProcess(["pgrep"], 0, stdout=pgrep_out, stderr=""),
                    ),
                ):
                    ok = controller.send_live_settings(
                        "DP-2",
                        WallpaperSettings(fps=120, scaling="stretch", no_fullscreen_pause=False, no_automute=True),
                        fields={"fps", "scaling"},
                    )

                self.assertTrue(ok)
                self.assertEqual(sock_dp2.recv(256), b"fps=120\nscaling=stretch\n")
                with self.assertRaises(TimeoutError):
                    sock_dp3.recv(256)
            finally:
                sock_dp2.close()
                sock_dp3.close()

    def test_send_live_settings_returns_false_without_socket_or_pid(self) -> None:
        controller = WallpaperEngineController()
        pgrep_out = "41999 /usr/local/bin/linux-wallpaperengine --volume 100 --screen-root DP-2 --bg /a\n"
        with tempfile.TemporaryDirectory() as tmpdir:
            with (
                patch.dict(os.environ, {"XDG_RUNTIME_DIR": tmpdir}),
                patch(
                    "we_gui.engine.subprocess.run",
                    return_value=subprocess.CompletedProcess(["pgrep"], 0, stdout=pgrep_out, stderr=""),
                ),
            ):
                self.assertFalse(
                    controller.send_live_settings("DP-2", WallpaperSettings(fps=60), fields={"fps"})
                )

            with patch(
                "we_gui.engine.subprocess.run",
                return_value=subprocess.CompletedProcess(["pgrep"], 1, stdout="", stderr=""),
            ):
                self.assertFalse(
                    controller.send_live_settings("DP-2", WallpaperSettings(fps=60), fields={"fps"})
                )


class AdvancedFlagsAndPauseTests(unittest.TestCase):
    def test_build_multi_command_emits_advanced_flags_and_clamp(self) -> None:
        controller = WallpaperEngineController("/usr/local/bin/linux-wallpaperengine")
        wp = Wallpaper(id="123", title="Test", wallpaper_type="scene", path=Path("/tmp/wp"))
        settings = WallpaperSettings(
            silent=True,
            clamp="border",
            disable_mouse=True,
            disable_parallax=True,
            disable_particles=True,
            no_audio_processing=True,
        )
        with patch("we_gui.engine.find_engine_binary", return_value=Path("/usr/local/bin/linux-wallpaperengine")):
            cmd = controller.build_multi_command({"DP-2": wp}, settings)

        self.assertIn("--disable-mouse", cmd)
        self.assertIn("--disable-parallax", cmd)
        self.assertIn("--disable-particles", cmd)
        self.assertIn("--no-audio-processing", cmd)
        idx = cmd.index("--clamp")
        self.assertEqual(cmd[idx + 1], "border")

    def test_pause_resume_and_terminate_sends_sigcont_before_sigterm(self) -> None:
        import signal

        controller = WallpaperEngineController()
        kill_calls: list[tuple[int, int]] = []

        with (
            patch.object(controller, "get_running_pids", return_value=[1111, 2222]),
            patch.object(controller, "is_running", return_value=True),
            patch("we_gui.engine.os.kill", side_effect=lambda pid, sig: kill_calls.append((pid, sig))),
        ):
            self.assertTrue(controller.pause_all())
            self.assertTrue(controller.is_paused())
            self.assertEqual(
                kill_calls,
                [(1111, signal.SIGSTOP), (2222, signal.SIGSTOP)],
            )

            kill_calls.clear()
            self.assertTrue(controller.resume_all())
            self.assertFalse(controller.is_paused())
            self.assertEqual(
                kill_calls,
                [(1111, signal.SIGCONT), (2222, signal.SIGCONT)],
            )

        term_calls: list[tuple[int, int]] = []
        with (
            patch("we_gui.engine.os.kill", side_effect=lambda pid, sig: term_calls.append((pid, sig))),
            patch("we_gui.engine.threading.Thread") as mock_thread,
        ):
            mock_thread.return_value.start = MagicMock()
            controller._terminate_pids([3333])
        self.assertEqual(term_calls, [(3333, signal.SIGCONT), (3333, signal.SIGTERM)])

    def test_fallback_binary_paths_includes_flatpak_app_bin(self) -> None:
        from we_gui.engine import FALLBACK_BINARY_PATHS

        self.assertIn(Path("/app/bin/linux-wallpaperengine"), FALLBACK_BINARY_PATHS)

    def test_monitor_geometry_parsing_across_backends(self) -> None:
        from we_gui.engine import _detect_via_wlr_randr, _detect_via_xrandr

        cosmic_out = (
            "\x1b[1mDP-2\x1b[0m \x1b[1;32m(enabled)\x1b[0m\n"
            "  Position: 0,0\n"
            "  Modes:\n"
            "    2560x1440 @ 165.000 Hz (current)\n"
            "\x1b[1mDP-3\x1b[0m \x1b[1;32m(enabled)\x1b[0m\n"
            "  Position: 2560,180\n"
            "  Modes:\n"
            "    1920x1080 @ 60.000 Hz (current)\n"
        )
        with (
            patch("we_gui.engine.shutil.which", return_value="/usr/bin/cosmic-randr"),
            patch("we_gui.engine.subprocess.check_output", return_value=cosmic_out),
        ):
            cmons = _detect_via_cosmic_randr()
        self.assertEqual((cmons[0].x, cmons[0].y, cmons[0].width, cmons[0].height), (0, 0, 2560, 1440))
        self.assertEqual((cmons[1].x, cmons[1].y, cmons[1].width, cmons[1].height), (2560, 180, 1920, 1080))

        wlr_out = (
            'DP-1 "LG"\n'
            "  Enabled: yes\n"
            "  Modes:\n"
            "    3440x1440 px, 144.000 Hz (preferred, current)\n"
            "  Position: -3440,0\n"
        )
        with (
            patch("we_gui.engine.shutil.which", return_value="/usr/bin/wlr-randr"),
            patch("we_gui.engine.subprocess.check_output", return_value=wlr_out),
        ):
            wmons = _detect_via_wlr_randr()
        self.assertEqual((wmons[0].x, wmons[0].y, wmons[0].width, wmons[0].height), (-3440, 0, 3440, 1440))

        xrandr_out = (
            "DP-1 connected primary 2560x1440+0+0 (normal left inverted right) 597mm x 336mm\n"
            "HDMI-1 connected 1920x1080+2560+0 (normal left inverted right) 527mm x 296mm\n"
        )
        with (
            patch("we_gui.engine.shutil.which", return_value="/usr/bin/xrandr"),
            patch("we_gui.engine.subprocess.check_output", return_value=xrandr_out),
        ):
            xmons = _detect_via_xrandr()
        self.assertEqual((xmons[0].width, xmons[0].height, xmons[0].x, xmons[0].y), (2560, 1440, 0, 0))
        self.assertEqual((xmons[1].width, xmons[1].height, xmons[1].x, xmons[1].y), (1920, 1080, 2560, 0))


if __name__ == "__main__":
    unittest.main()
