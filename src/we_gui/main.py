"""Application entry point for Linux Wallpaper Engine GUI."""

from __future__ import annotations

import sys
from pathlib import Path


def _run_restore() -> int:
    from .autostart import restore_last_state

    restore_last_state()
    return 0


def _run_gui(start_minimized: bool = False) -> int:
    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")

    from gi.repository import Adw, Gdk, Gio, Gtk

    from . import APP_ID
    from .ui.main_window import MainWindow
    from .ui.wallpaper_card import shutdown_thumbnail_loader

    class WallpaperEngineApplication(Adw.Application):
        """GTK4/Libadwaita application wrapper."""

        def __init__(self) -> None:
            super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
            self._window: MainWindow | None = None
            self._first_activate: bool = True

        def do_startup(self) -> None:
            Adw.Application.do_startup(self)
            self._load_css()

        def do_activate(self) -> None:
            if self._window is None:
                self._window = MainWindow(application=self)
            if self._first_activate and start_minimized and self._window.tray_active:
                self._first_activate = False
                self._window.set_visible(False)
                self._window._update_tray_state()
                return
            self._first_activate = False
            self._window.present()
            self._window._update_tray_state()

        def do_shutdown(self) -> None:
            shutdown_thumbnail_loader()
            Adw.Application.do_shutdown(self)

        def _load_css(self) -> None:
            css_path = Path(__file__).parent / "ui" / "style.css"
            if not css_path.is_file():
                return
            provider = Gtk.CssProvider()
            provider.load_from_path(str(css_path))
            display = Gdk.Display.get_default()
            if display is not None:
                Gtk.StyleContext.add_provider_for_display(
                    display,
                    provider,
                    Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
                )

    app = WallpaperEngineApplication()
    gtk_argv = [arg for arg in sys.argv if arg != "--minimized"]
    return app.run(gtk_argv)


def main() -> int:
    if "--restore" in sys.argv[1:]:
        return _run_restore()
    start_minimized = "--minimized" in sys.argv[1:]
    return _run_gui(start_minimized=start_minimized)


if __name__ == "__main__":
    raise SystemExit(main())
