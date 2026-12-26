"""Unit tests for pure Gio.DBus StatusNotifierItem tray helpers."""

from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from gi.repository import Gio

from we_gui.tray import (
    DBUSMENU_XML,
    MENU_ID_NEXT_WALLPAPER,
    MENU_ID_QUIT,
    MENU_ID_STOP_ALL,
    MENU_ID_TOGGLE_MUTE,
    MENU_ID_TOGGLE_PAUSE,
    MENU_ID_TOGGLE_WINDOW,
    MENU_INTERFACE,
    SNI_INTERFACE,
    SNI_XML,
    StatusNotifierTray,
    build_tray_menu_items,
)


class TrayTests(unittest.TestCase):
    def test_dbus_xml_parses_cleanly(self) -> None:
        sni_node = Gio.DBusNodeInfo.new_for_xml(SNI_XML)
        self.assertIsNotNone(sni_node.lookup_interface(SNI_INTERFACE))
        menu_node = Gio.DBusNodeInfo.new_for_xml(DBUSMENU_XML)
        self.assertIsNotNone(menu_node.lookup_interface(MENU_INTERFACE))

    def test_build_tray_menu_items_idle_and_active(self) -> None:
        idle = {
            int(it["id"]): it
            for it in build_tray_menu_items(
                window_visible=False,
                is_muted=False,
                is_paused=False,
                has_active=False,
                has_playlist=False,
            )
        }
        self.assertEqual(idle[MENU_ID_TOGGLE_WINDOW]["label"], "Show Window")
        self.assertEqual(idle[MENU_ID_TOGGLE_MUTE]["label"], "Mute")
        self.assertEqual(idle[MENU_ID_TOGGLE_PAUSE]["label"], "Pause")
        self.assertFalse(idle[MENU_ID_TOGGLE_PAUSE]["enabled"])
        self.assertFalse(idle[MENU_ID_NEXT_WALLPAPER]["enabled"])
        self.assertFalse(idle[MENU_ID_STOP_ALL]["enabled"])
        self.assertTrue(idle[MENU_ID_QUIT]["enabled"])

        active = {
            int(it["id"]): it
            for it in build_tray_menu_items(
                window_visible=True,
                is_muted=True,
                is_paused=True,
                has_active=True,
                has_playlist=True,
            )
        }
        self.assertEqual(active[MENU_ID_TOGGLE_WINDOW]["label"], "Hide Window")
        self.assertEqual(active[MENU_ID_TOGGLE_MUTE]["label"], "Unmute")
        self.assertEqual(active[MENU_ID_TOGGLE_PAUSE]["label"], "Resume")
        self.assertTrue(active[MENU_ID_TOGGLE_PAUSE]["enabled"])
        self.assertTrue(active[MENU_ID_NEXT_WALLPAPER]["enabled"])
        self.assertTrue(active[MENU_ID_STOP_ALL]["enabled"])

    def test_start_degrades_gracefully_without_session_bus(self) -> None:
        noop = MagicMock()
        tray = StatusNotifierTray(
            on_toggle_window=noop,
            on_toggle_mute=noop,
            on_toggle_pause=noop,
            on_next_wallpaper=noop,
            on_stop_all=noop,
            on_quit=noop,
        )
        with patch("we_gui.tray.Gio.bus_get_sync", side_effect=RuntimeError("no dbus")):
            self.assertFalse(tray.start())
        self.assertFalse(tray.active)
        tray.stop()


if __name__ == "__main__":
    unittest.main()
