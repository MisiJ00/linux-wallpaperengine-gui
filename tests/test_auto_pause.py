"""Unit tests for reason-based auto-pause arbiter and trigger helpers."""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from we_gui.auto_pause import (
    AutoPauseMonitor,
    PauseArbiter,
    match_running_pause_apps,
    parse_pause_apps_text,
    read_sysfs_on_battery,
)


class PauseArbiterTests(unittest.TestCase):
    def test_overlapping_reasons_and_transitions(self) -> None:
        arb = PauseArbiter()
        self.assertFalse(arb.is_paused)
        self.assertEqual(arb.summary_label(), "")

        self.assertTrue(arb.set_reason("battery", True))
        self.assertIsNone(arb.set_reason("battery", True))
        self.assertIsNone(arb.set_reason("gamemode", True))
        self.assertEqual(arb.summary_label(), "GameMode")

        # Removing one reason while another remains does not resume
        self.assertIsNone(arb.set_reason("gamemode", False))
        self.assertTrue(arb.is_paused)
        self.assertEqual(arb.summary_label(), "Battery")

        # Removing the last reason resumes
        self.assertFalse(arb.set_reason("battery", False))
        self.assertFalse(arb.is_paused)
        self.assertIsNone(arb.set_reason("battery", False))

    def test_manual_and_app_reasons(self) -> None:
        arb = PauseArbiter()
        self.assertTrue(arb.set_reason("app:blender", True))
        self.assertEqual(arb.summary_label(), "blender")
        self.assertIsNone(arb.set_reason("manual", True))
        self.assertEqual(arb.summary_label(), "Manual")
        self.assertIsNone(arb.clear_prefix("app:"))
        self.assertTrue(arb.is_paused)
        self.assertFalse(arb.clear_all())
        self.assertIsNone(arb.clear_all())


class AutoPauseHelpersTests(unittest.TestCase):
    def test_parse_pause_apps_text_deduplicates(self) -> None:
        self.assertEqual(
            parse_pause_apps_text(" blender, OBS , , blender , steam_app.exe "),
            ["blender", "OBS", "steam_app.exe"],
        )

    def test_read_sysfs_on_battery_states(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Desktop: no battery
            self.assertFalse(read_sysfs_on_battery(root))

            ac = root / "AC"
            ac.mkdir()
            (ac / "type").write_text("Mains\n")
            (ac / "status").write_text("Online\n")
            self.assertFalse(read_sysfs_on_battery(root))

            bat = root / "BAT0"
            bat.mkdir()
            (bat / "type").write_text("Battery\n")
            (bat / "status").write_text("Charging\n")
            self.assertFalse(read_sysfs_on_battery(root))

            (bat / "status").write_text("Discharging\n")
            self.assertTrue(read_sysfs_on_battery(root))

    def test_match_running_pause_apps_excludes_self_and_engine(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proc = Path(tmp)

            def add_proc(pid: int, comm: str, argv0: str = "") -> None:
                d = proc / str(pid)
                d.mkdir()
                (d / "comm").write_text(f"{comm}\n")
                if argv0:
                    (d / "cmdline").write_bytes(argv0.encode("utf-8") + b"\x00--flag\x00")

            add_proc(100, "blender", "/usr/bin/blender")
            add_proc(101, "game.exe", "Z:\\games\\Cyberpunk2077.exe")
            add_proc(102, "linux-wallpaper", "/usr/local/bin/linux-wallpaperengine")
            add_proc(103, "python3", "/usr/bin/blender")  # own pid excluded below
            add_proc(104, "obs-studio", "/usr/bin/obs")
            (proc / "not-a-pid").mkdir()

            matched = match_running_pause_apps(
                ["blender", "cyberpunk2077", "linux-wallpaperengine", "obs", ""],
                proc_root=proc,
                self_pid=103,
            )
            self.assertEqual(matched, ["blender", "cyberpunk2077", "obs"])

    def test_monitor_disabling_rule_clears_reason_and_degrades_gracefully(self) -> None:
        events: list[tuple[str, bool]] = []
        app_events: list[list[str]] = []
        mon = AutoPauseMonitor(
            lambda reason, active: events.append((reason, active)),
            lambda apps: app_events.append(apps),
        )
        with (
            patch("we_gui.auto_pause.read_sysfs_on_battery", return_value=True),
            patch("gi.repository.Gio.bus_get_sync", side_effect=RuntimeError("no bus")),
        ):
            mon.start()
            mon.configure(on_battery=True, on_power_saver=False, on_gamemode=False, pause_apps=[])
            self.assertIn(("battery", True), events)
            events.clear()
            mon.configure(on_battery=False, on_power_saver=False, on_gamemode=False, pause_apps=[])
            self.assertIn(("battery", False), events)
            mon.stop()


if __name__ == "__main__":
    unittest.main()
