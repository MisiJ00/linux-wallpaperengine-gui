"""Main application window with preview gallery, search, and type filters."""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gio, Gtk  # noqa: E402

from .. import APP_NAME  # noqa: E402
from ..config import load_config, save_config  # noqa: E402
from ..engine import WallpaperEngineController, detect_monitors  # noqa: E402
from ..models import AppConfig, Monitor, Wallpaper  # noqa: E402
from ..scanner import scan_wallpapers  # noqa: E402
from .wallpaper_card import WallpaperCard  # noqa: E402


class MainWindow(Adw.ApplicationWindow):
    """Primary window hosting the wallpaper preview gallery."""

    def __init__(self, application: Adw.Application) -> None:
        super().__init__(application=application)
        self.set_title(APP_NAME)
        self.set_default_size(1060, 720)
        self.set_size_request(520, 420)

        self._config: AppConfig = load_config()
        self._engine = WallpaperEngineController(self._config.binary_path)
        self._monitors: list[Monitor] = detect_monitors()
        self._wallpapers: list[Wallpaper] = []
        self._cards_by_id: dict[str, WallpaperCard] = {}
        self._active_filter: str = "all"
        self._search_query: str = ""
        self._filter_buttons: dict[str, Gtk.ToggleButton] = {}

        self._build_ui()
        self._setup_shortcuts()
        self._refresh_wallpapers()

    @property
    def _target_monitor(self) -> str:
        if self._monitors:
            for mon in self._monitors:
                if mon.is_primary:
                    return mon.name
            return self._monitors[0].name
        return "DP-1"

    def _build_ui(self) -> None:
        self._toast_overlay = Adw.ToastOverlay()
        self.set_content(self._toast_overlay)

        toolbar_view = Adw.ToolbarView()
        self._toast_overlay.set_child(toolbar_view)

        # Header bar
        header = Adw.HeaderBar()
        self._window_title = Adw.WindowTitle(title=APP_NAME, subtitle="")
        header.set_title_widget(self._window_title)

        # Search toggle (left)
        self._search_button = Gtk.ToggleButton(icon_name="system-search-symbolic")
        self._search_button.set_tooltip_text("Search wallpapers (Ctrl+F)")
        header.pack_start(self._search_button)

        # Refresh button (left)
        refresh_btn = Gtk.Button(icon_name="view-refresh-symbolic")
        refresh_btn.set_tooltip_text("Rescan Steam Workshop folder")
        refresh_btn.connect("clicked", lambda *_: self._refresh_wallpapers(show_toast=True))
        header.pack_start(refresh_btn)

        # Stop wallpaper button (right)
        self._stop_button = Gtk.Button(icon_name="media-playback-stop-symbolic")
        self._stop_button.set_tooltip_text("Stop active wallpaper")
        self._stop_button.add_css_class("destructive-action")
        self._stop_button.connect("clicked", self._on_stop_clicked)
        header.pack_end(self._stop_button)

        toolbar_view.add_top_bar(header)

        # Search bar
        self._search_bar = Gtk.SearchBar()
        self._search_entry = Gtk.SearchEntry()
        self._search_entry.set_placeholder_text("Search by title, tag, or Workshop ID...")
        self._search_entry.set_hexpand(True)
        self._search_entry.set_size_request(360, -1)
        self._search_entry.connect("search-changed", self._on_search_changed)
        self._search_bar.set_child(self._search_entry)
        self._search_bar.connect_entry(self._search_entry)
        self._search_bar.set_key_capture_widget(self)
        self._search_button.bind_property(
            "active",
            self._search_bar,
            "search-mode-enabled",
            Gio.BindingFlags.BIDIRECTIONAL | Gio.BindingFlags.SYNC_CREATE,
        )
        toolbar_view.add_top_bar(self._search_bar)

        # Missing engine banner
        self._engine_banner = Adw.Banner(
            title="linux-wallpaperengine binary not found in PATH — install it to apply wallpapers."
        )
        self._engine_banner.set_revealed(self._engine.binary is None)
        toolbar_view.add_top_bar(self._engine_banner)

        # Filter bar
        filter_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        filter_box.add_css_class("filter-bar")

        first_btn: Gtk.ToggleButton | None = None
        for key, label in (("all", "All"), ("scene", "Scene"), ("video", "Video"), ("web", "Web")):
            btn = Gtk.ToggleButton(label=label)
            btn.add_css_class("filter-pill")
            btn.add_css_class("flat")
            if first_btn is None:
                btn.set_active(True)
                first_btn = btn
            else:
                btn.set_group(first_btn)
            btn.connect("toggled", self._on_filter_toggled, key)
            self._filter_buttons[key] = btn
            filter_box.append(btn)

        spacer = Gtk.Box()
        spacer.set_hexpand(True)
        filter_box.append(spacer)

        # Quick mute toggle
        self._mute_button = Gtk.ToggleButton()
        self._mute_button.set_active(self._config.default_settings.silent)
        self._mute_button.add_css_class("flat")
        self._update_mute_button_ui()
        self._mute_button.connect("toggled", self._on_mute_toggled)
        filter_box.append(self._mute_button)

        toolbar_view.add_top_bar(filter_box)

        # Main content stack
        self._stack = Gtk.Stack()
        self._stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self._stack.set_transition_duration(150)

        # Gallery view
        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scrolled.set_vexpand(True)

        self._flowbox = Gtk.FlowBox()
        self._flowbox.add_css_class("wallpaper-flowbox")
        self._flowbox.set_valign(Gtk.Align.START)
        self._flowbox.set_max_children_per_line(8)
        self._flowbox.set_min_children_per_line(2)
        self._flowbox.set_column_spacing(14)
        self._flowbox.set_row_spacing(14)
        self._flowbox.set_homogeneous(True)
        self._flowbox.set_selection_mode(Gtk.SelectionMode.NONE)
        self._flowbox.set_activate_on_single_click(True)
        self._flowbox.connect("child-activated", self._on_wallpaper_activated)

        scrolled.set_child(self._flowbox)
        self._stack.add_named(scrolled, "gallery")

        # Empty state (no Steam wallpapers found)
        empty_page = Adw.StatusPage()
        empty_page.set_icon_name("folder-pictures-symbolic")
        empty_page.set_title("No Wallpapers Found")
        empty_page.set_description(
            "Subscribe to wallpapers in the Steam Workshop for Wallpaper Engine (App ID 431960), "
            "then click Refresh."
        )
        empty_refresh = Gtk.Button(label="Rescan Workshop Folder")
        empty_refresh.add_css_class("suggested-action")
        empty_refresh.add_css_class("pill")
        empty_refresh.set_halign(Gtk.Align.CENTER)
        empty_refresh.connect("clicked", lambda *_: self._refresh_wallpapers(show_toast=True))
        empty_page.set_child(empty_refresh)
        self._stack.add_named(empty_page, "empty")

        # No filter/search results state
        no_results = Adw.StatusPage()
        no_results.set_icon_name("system-search-symbolic")
        no_results.set_title("No Matching Wallpapers")
        no_results.set_description("Try a different search term or reset your filter.")
        reset_btn = Gtk.Button(label="Reset Filters")
        reset_btn.add_css_class("pill")
        reset_btn.set_halign(Gtk.Align.CENTER)
        reset_btn.connect("clicked", self._on_reset_filters)
        no_results.set_child(reset_btn)
        self._stack.add_named(no_results, "no_results")

        toolbar_view.set_content(self._stack)
        self._update_stop_button()

    def _setup_shortcuts(self) -> None:
        action = Gio.SimpleAction.new("focus-search", None)
        action.connect("activate", self._on_focus_search)
        self.add_action(action)
        app = self.get_application()
        if app is not None:
            app.set_accels_for_action("win.focus-search", ["<Control>f"])

    def _on_focus_search(self, *_args: object) -> None:
        self._search_bar.set_search_mode(True)
        self._search_entry.grab_focus()

    def _refresh_wallpapers(self, show_toast: bool = False) -> None:
        self._monitors = detect_monitors()
        self._wallpapers = scan_wallpapers(self._config.custom_workshop_dirs)
        self._engine_banner.set_revealed(self._engine.binary is None)
        self._update_filter_counts()
        self._rebuild_gallery()
        self._update_subtitle()
        self._update_stop_button()

        if show_toast:
            self._show_toast(f"Found {len(self._wallpapers)} wallpapers")

    def _update_subtitle(self) -> None:
        count = len(self._wallpapers)
        mon_text = self._target_monitor
        self._window_title.set_subtitle(f"{count} wallpapers · Display: {mon_text}")

    def _update_filter_counts(self) -> None:
        counts = {"all": len(self._wallpapers), "scene": 0, "video": 0, "web": 0}
        for wp in self._wallpapers:
            if wp.wallpaper_type in counts:
                counts[wp.wallpaper_type] += 1

        labels = {"all": "All", "scene": "Scene", "video": "Video", "web": "Web"}
        for key, btn in self._filter_buttons.items():
            btn.set_label(f"{labels[key]} ({counts[key]})")

    def _rebuild_gallery(self) -> None:
        while (child := self._flowbox.get_first_child()) is not None:
            self._flowbox.remove(child)
        self._cards_by_id.clear()

        if not self._wallpapers:
            self._stack.set_visible_child_name("empty")
            return

        active_id = self._config.active_wallpapers.get(self._target_monitor)
        shown = 0

        for wp in self._wallpapers:
            if self._active_filter != "all" and wp.wallpaper_type != self._active_filter:
                continue
            if not wp.matches_query(self._search_query):
                continue

            card = WallpaperCard(wp, is_active=(wp.id == active_id))
            self._cards_by_id[wp.id] = card
            self._flowbox.append(card)
            shown += 1

        if shown == 0:
            self._stack.set_visible_child_name("no_results")
        else:
            self._stack.set_visible_child_name("gallery")

    def _on_filter_toggled(self, button: Gtk.ToggleButton, key: str) -> None:
        if not button.get_active():
            return
        self._active_filter = key
        self._rebuild_gallery()

    def _on_search_changed(self, entry: Gtk.SearchEntry) -> None:
        self._search_query = entry.get_text()
        self._rebuild_gallery()

    def _on_reset_filters(self, *_args: object) -> None:
        self._search_entry.set_text("")
        self._search_query = ""
        self._filter_buttons["all"].set_active(True)
        self._active_filter = "all"
        self._rebuild_gallery()

    def _on_mute_toggled(self, button: Gtk.ToggleButton) -> None:
        self._config.default_settings.silent = button.get_active()
        save_config(self._config)
        self._update_mute_button_ui()

    def _update_mute_button_ui(self) -> None:
        if self._mute_button.get_active():
            self._mute_button.set_icon_name("audio-volume-muted-symbolic")
            self._mute_button.set_tooltip_text("Audio muted (click to enable sound)")
        else:
            self._mute_button.set_icon_name("audio-volume-high-symbolic")
            self._mute_button.set_tooltip_text("Audio enabled (click to mute)")

    def _on_wallpaper_activated(self, _flowbox: Gtk.FlowBox, child: Gtk.FlowBoxChild) -> None:
        card = child.get_child()
        if not isinstance(card, WallpaperCard):
            return

        wp = card.wallpaper
        monitor = self._target_monitor
        try:
            self._engine.apply(wp, monitor, self._config.default_settings)
        except FileNotFoundError:
            self._engine_banner.set_revealed(True)
            self._show_toast("linux-wallpaperengine not found")
            return
        except Exception as exc:
            self._show_toast(f"Failed to start wallpaper: {exc}")
            return

        self._config.active_wallpapers[monitor] = wp.id
        save_config(self._config)

        for wid, c in self._cards_by_id.items():
            c.set_active(wid == wp.id)

        self._update_stop_button(running=True)
        self._show_toast(f"Applied “{wp.title}” on {monitor}")

    def _on_stop_clicked(self, *_args: object) -> None:
        self._engine.stop()
        self._config.active_wallpapers.pop(self._target_monitor, None)
        save_config(self._config)
        for card in self._cards_by_id.values():
            card.set_active(False)
        self._update_stop_button(running=False)
        self._show_toast("Wallpaper stopped")

    def _update_stop_button(self, running: bool | None = None) -> None:
        is_running = self._engine.is_running() if running is None else running
        self._stop_button.set_sensitive(is_running)

    def _show_toast(self, message: str) -> None:
        toast = Adw.Toast.new(message)
        toast.set_timeout(2)
        self._toast_overlay.add_toast(toast)
