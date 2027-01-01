"""Main application window with compact gallery, header monitor switcher, and right inspector."""

from __future__ import annotations

import json
from pathlib import Path
from dataclasses import replace
import random
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
gi.require_version("GdkPixbuf", "2.0")

from gi.repository import Adw, Gdk, GdkPixbuf, Gio, GLib, GObject, Gtk, Pango  # noqa: E402

from .. import APP_NAME  # noqa: E402
from ..autostart import is_autostart_enabled, set_autostart  # noqa: E402
from ..auto_pause import AutoPauseMonitor, PauseArbiter, parse_pause_apps_text  # noqa: E402
from ..config import load_config, save_config  # noqa: E402
from ..engine import WallpaperEngineController, create_engine_controller, detect_monitors  # noqa: E402
from ..models import (  # noqa: E402
    AppConfig,
    ClampMode,
    Monitor,
    ScalingMode,
    SortMode,
    Wallpaper,
    WallpaperProperty,
    WallpaperSettings,
    WaylandLayer,
)
from ..importer import (  # noqa: E402
    SUPPORTED_MEDIA_EXTENSIONS,
    import_local_media,
    is_local_wallpaper,
)
from ..playlists import get_playlist, pick_next_wallpaper, toggle_wallpaper_in_playlist  # noqa: E402
from ..profiles import get_profile, resolve_profile_assignments  # noqa: E402
from ..remote import RemoteControlService  # noqa: E402
from ..scanner import (  # noqa: E402
    can_delete_wallpaper,
    delete_wallpaper,
    get_workshop_dirs,
    load_wallpaper_properties,
    scan_wallpapers,
)
from ..span import prepare_span_wallpapers  # noqa: E402
from ..tray import StatusNotifierTray  # noqa: E402
from ..watcher import WorkshopWatcher, open_steam_workshop  # noqa: E402
from .display_overview import DisplayOverviewBar  # noqa: E402
from .playlists_dialog import PlaylistsDialog  # noqa: E402
from .profiles_dialog import ProfilesDialog  # noqa: E402
from .setup_assistant import SetupAssistantDialog  # noqa: E402
from .wallpaper_card import (  # noqa: E402
    CoverThumbnailPaintable,
    WallpaperCard,
    shutdown_thumbnail_loader,
)
from .workshop_view import WorkshopView, shutdown_workshop_loader  # noqa: E402


_SORT_OPTIONS: tuple[tuple[SortMode, str], ...] = (
    ("title_asc", "A–Z"),
    ("title_desc", "Z–A"),
    ("newest", "Newest"),
    ("favorites", "Favorites"),
)


class MainWindow(Adw.ApplicationWindow):
    """Operate-mode studio window hosting the wallpaper gallery and right-side inspector."""

    def __init__(self, application: Adw.Application) -> None:
        super().__init__(application=application)
        self.set_title(APP_NAME)
        self.set_default_size(1200, 760)
        self.set_size_request(720, 480)

        self._config: AppConfig = load_config()
        self._engine = create_engine_controller(
            self._config.binary_path,
            backend=self._config.backend,
            wayland_layer=self._config.wayland_layer,
        )
        self._monitors: list[Monitor] = detect_monitors()
        self._selected_monitor: str = self._default_monitor_name()
        self._wallpapers: list[Wallpaper] = []
        self._wallpapers_by_id: dict[str, Wallpaper] = {}
        self._cards_by_id: dict[str, WallpaperCard] = {}
        self._active_filter: str = "all"
        self._search_query: str = ""
        self._filter_buttons: dict[str, Gtk.ToggleButton] = {}
        self._filter_count_labels: dict[str, Gtk.Label] = {}
        self._monitor_buttons: dict[str, Gtk.ToggleButton] = {}
        self._monitor_dots: dict[str, Gtk.Box] = {}
        self._audio_source_buttons: dict[str, Gtk.ToggleButton] = {}
        self._engine_running: bool = False
        self._syncing_settings_ui: bool = False
        self._volume_debounce_id: int = 0
        self._prop_debounce_id: int = 0
        self._apply_seq: int = 0
        self._scan_seq: int = 0
        self._initial_restore_checked: bool = False
        self._watcher = WorkshopWatcher(self._on_workshop_fs_change)
        self._playlist_timers: dict[str, int] = {}
        self._playlist_timer_specs: dict[str, tuple[str, int]] = {}
        self._quitting: bool = False
        self._tray = StatusNotifierTray(
            on_toggle_window=self._on_tray_toggle_window,
            on_toggle_mute=self._on_shortcut_mute,
            on_toggle_pause=self._on_shortcut_pause,
            on_next_wallpaper=self._on_next_playlist_clicked,
            on_stop_all=self._on_stop_all_clicked,
            on_quit=self._on_quit_app,
        )
        self._tray_active: bool = self._tray.start()
        self._pause_arbiter = PauseArbiter()
        self._auto_pause = AutoPauseMonitor(
            self._on_auto_pause_reason_changed,
            self._on_auto_pause_apps_changed,
        )
        self._remote = RemoteControlService(
            {
                "Next": self._remote_next,
                "Random": self._remote_random,
                "Pause": self._remote_pause,
                "Resume": self._remote_resume,
                "TogglePause": self._remote_toggle_pause,
                "Mute": self._remote_mute,
                "Unmute": self._remote_unmute,
                "ToggleMute": self._remote_toggle_mute,
                "Stop": self._remote_stop,
                "ApplyWallpaper": self._remote_apply_wallpaper,
                "ApplyProfile": self._remote_apply_profile,
                "GetStatus": self._remote_get_status,
                "ShowWindow": self._remote_show_window,
                "Quit": self._remote_quit,
            },
            dbus_connection=application.get_dbus_connection(),
        )
        self._remote.start()
        self._fps_buttons: dict[int, Gtk.ToggleButton] = {}
        self._scaling_buttons: dict[ScalingMode, Gtk.ToggleButton] = {}
        self._clamp_buttons: dict[ClampMode, Gtk.ToggleButton] = {}
        self._layer_buttons: dict[WaylandLayer, Gtk.ToggleButton] = {}
        self._inspector_wp_id: str | None = None
        self._rendered_props_wp_id: str | None = None
        self._props_cache: dict[str, list[WallpaperProperty]] = {}

        self._build_ui()
        self._setup_shortcuts()
        self._auto_pause.configure(
            on_battery=self._config.pause_on_battery,
            on_power_saver=self._config.pause_on_power_saver,
            on_gamemode=self._config.pause_on_gamemode,
            pause_apps=self._config.pause_apps,
        )
        self._auto_pause.start()
        self.connect("close-request", self._on_close_request)
        self._refresh_wallpapers()

    @property
    def tray_active(self) -> bool:
        return self._tray_active

    def _save_session_state(self) -> None:
        self._config.last_selected_monitor = self._selected_monitor
        save_config(self._config)

    def _on_close_request(self, *_args: object) -> bool:
        self._save_session_state()
        if self._config.minimize_to_tray and self._tray_active and not self._quitting:
            self.set_visible(False)
            self._update_tray_state()
            return True
        self._on_quit_app()
        return False

    def _on_quit_app(self, *_args: object) -> None:
        self._quitting = True
        self._save_session_state()
        self._remote.stop()
        self._auto_pause.stop()
        self._cancel_all_playlist_timers()
        self._watcher.stop()
        self._tray.stop()
        shutdown_thumbnail_loader()
        shutdown_workshop_loader()
        app = self.get_application()
        if app is not None:
            app.quit()

    def _on_tray_toggle_window(self) -> None:
        if self.get_visible():
            self.set_visible(False)
        else:
            self.present()
        self._update_tray_state()

    def _update_tray_state(self) -> None:
        if not self._tray_active:
            return
        has_active = self._engine_running and bool(self._config.active_wallpapers)
        is_paused = self._engine.is_paused()
        has_playlist = bool(self._config.active_playlists)
        is_muted = not bool(self._config.audio_monitor)
        if has_active:
            n = len(self._config.active_wallpapers)
            tooltip = f"{n} display{'s' if n != 1 else ''} active"
            if is_paused:
                reason = self._pause_arbiter.summary_label()
                tooltip += f" (paused: {reason})" if reason else " (paused)"
        else:
            tooltip = "Idle"
        self._tray.update_state(
            window_visible=self.get_visible(),
            is_muted=is_muted,
            is_paused=is_paused,
            has_active=has_active,
            has_playlist=has_playlist,
            tooltip=tooltip,
        )

    def _default_monitor_name(self) -> str:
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

        # Compact unified HeaderBar: view switcher + controls (left), monitor switcher (center), controls (right)
        header = Adw.HeaderBar()

        view_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        view_box.add_css_class("segmented-control")
        self._lib_view_btn = Gtk.ToggleButton(label="Library")
        self._lib_view_btn.add_css_class("segmented-btn")
        self._lib_view_btn.set_active(True)
        self._lib_view_btn.connect("toggled", self._on_view_mode_toggled, "library")
        view_box.append(self._lib_view_btn)

        self._ws_view_btn = Gtk.ToggleButton(label="Workshop")
        self._ws_view_btn.add_css_class("segmented-btn")
        self._ws_view_btn.set_group(self._lib_view_btn)
        self._ws_view_btn.set_tooltip_text("Browse Steam Workshop in-app (Ctrl+Shift+W)")
        self._ws_view_btn.connect("toggled", self._on_view_mode_toggled, "workshop")
        view_box.append(self._ws_view_btn)
        header.pack_start(view_box)

        self._search_entry = Gtk.SearchEntry()
        self._search_entry.set_placeholder_text("Search")
        self._search_entry.add_css_class("header-search")
        self._search_entry.set_tooltip_text("Search by title, tag, or ID (Ctrl+F)")
        self._search_entry.connect("search-changed", self._on_search_changed)
        header.pack_start(self._search_entry)

        # Center: segmented multi-monitor switcher
        self._monitor_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        self._monitor_box.add_css_class("segmented-control")
        header.set_title_widget(self._monitor_box)

        # Right: primary menu, inspector toggle & quick mute
        primary_menu = Gio.Menu()
        sec_org = Gio.Menu()
        sec_org.append("Playlists & rotation", "win.open-playlists")
        sec_org.append("Profiles & presets", "win.open-profiles")
        sec_org.append("Random wallpaper", "win.random-wallpaper")
        primary_menu.append_section(None, sec_org)

        sec_lib = Gio.Menu()
        sec_lib.append("Import local media…", "win.import-local")
        sec_lib.append("Rescan library", "win.rescan-workshop")
        sec_lib.append("Setup & paths…", "win.open-setup")
        primary_menu.append_section(None, sec_lib)

        sec_app = Gio.Menu()
        sec_app.append("Keyboard shortcuts", "win.show-shortcuts")
        sec_app.append("Quit", "win.quit-app")
        primary_menu.append_section(None, sec_app)

        menu_btn = Gtk.MenuButton(icon_name="open-menu-symbolic")
        menu_btn.set_menu_model(primary_menu)
        menu_btn.set_tooltip_text("Main menu")
        header.pack_end(menu_btn)

        self._inspector_toggle = Gtk.ToggleButton(icon_name="sidebar-show-right-symbolic")
        self._inspector_toggle.set_tooltip_text("Toggle wallpaper settings")
        header.pack_end(self._inspector_toggle)

        self._mute_button = Gtk.ToggleButton()
        self._mute_button.set_active(self._config.default_settings.silent)
        self._update_mute_button_ui()
        self._mute_button.connect("toggled", self._on_mute_toggled)
        header.pack_end(self._mute_button)

        toolbar_view.add_top_bar(header)

        # Missing engine banner with built-in setup assistant trigger
        self._engine_banner = Adw.Banner(title=self._missing_backend_banner_title())
        self._engine_banner.set_button_label("Setup assistant")
        self._engine_banner.connect("button-clicked", self._on_open_setup_assistant)
        self._engine_banner.set_revealed(self._engine.binary is None)
        toolbar_view.add_top_bar(self._engine_banner)

        # Sub-toolbar: type filters (left), audio source selector (center, below displays), status & stop (right)
        strip = Gtk.CenterBox()
        strip.add_css_class("toolbar-strip")

        start_strip = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)

        filter_group = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        filter_group.add_css_class("segmented-control")
        first_btn: Gtk.ToggleButton | None = None
        for key, label in (
            ("all", "All"),
            ("favorites", ""),
            ("scene", "Scene"),
            ("video", "Video"),
            ("web", "Web"),
            ("other", "Other"),
        ):
            btn = Gtk.ToggleButton()
            btn.add_css_class("segmented-btn")

            btn_content = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            if key == "favorites":
                btn.set_tooltip_text("Favorites")
                fav_icon = Gtk.Image.new_from_icon_name("starred-symbolic")
                fav_icon.set_pixel_size(13)
                btn_content.append(fav_icon)
            else:
                text_lbl = Gtk.Label(label=label)
                btn_content.append(text_lbl)
            count_lbl = Gtk.Label(label="0")
            count_lbl.add_css_class("filter-count")
            btn_content.append(count_lbl)
            btn.set_child(btn_content)

            if first_btn is None:
                btn.set_active(True)
                first_btn = btn
            else:
                btn.set_group(first_btn)

            btn.connect("toggled", self._on_filter_toggled, key)
            self._filter_buttons[key] = btn
            self._filter_count_labels[key] = count_lbl
            filter_group.append(btn)

        start_strip.append(filter_group)

        self._sort_dropdown = Gtk.DropDown.new_from_strings([lbl for _, lbl in _SORT_OPTIONS])
        self._sort_dropdown.add_css_class("sort-dropdown")
        self._sort_dropdown.set_tooltip_text("Sort wallpapers")
        sort_keys = [k for k, _ in _SORT_OPTIONS]
        if self._config.sort_mode in sort_keys:
            self._sort_dropdown.set_selected(sort_keys.index(self._config.sort_mode))
        self._sort_dropdown.connect("notify::selected", self._on_sort_changed)
        start_strip.append(self._sort_dropdown)

        strip.set_start_widget(start_strip)

        # Center: Audio source selector (Off | DP-2 | DP-3) directly under display switcher
        self._audio_source_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        self._audio_source_box.add_css_class("segmented-control")
        strip.set_center_widget(self._audio_source_box)

        right_strip = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)

        self._status_summary = Gtk.Label(label="")
        self._status_summary.add_css_class("status-summary")
        self._status_summary.set_margin_end(6)
        right_strip.append(self._status_summary)

        random_btn = Gtk.Button(icon_name="media-playlist-shuffle-symbolic")
        random_btn.add_css_class("flat")
        random_btn.set_tooltip_text("Apply random wallpaper (Ctrl+Shift+R)")
        random_btn.connect("clicked", self._on_random_wallpaper)
        right_strip.append(random_btn)

        playlists_btn = Gtk.Button(icon_name="view-list-symbolic")
        playlists_btn.add_css_class("flat")
        playlists_btn.set_tooltip_text("Playlists & rotation (Ctrl+L)")
        playlists_btn.connect("clicked", self._on_open_playlists_dialog)
        right_strip.append(playlists_btn)

        profiles_btn = Gtk.Button(icon_name="user-bookmarks-symbolic")
        profiles_btn.add_css_class("flat")
        profiles_btn.set_tooltip_text("Profiles & presets (Ctrl+Shift+P)")
        profiles_btn.connect("clicked", self._on_open_profiles_dialog)
        right_strip.append(profiles_btn)

        strip_sep = Gtk.Separator(orientation=Gtk.Orientation.VERTICAL)
        strip_sep.add_css_class("toolbar-sep")
        right_strip.append(strip_sep)

        self._stop_all_button = Gtk.Button(label="Stop all")
        self._stop_all_button.add_css_class("flat")
        self._stop_all_button.set_tooltip_text("Stop wallpapers on all displays")
        self._stop_all_button.connect("clicked", self._on_stop_all_clicked)
        self._stop_all_button.set_visible(False)
        right_strip.append(self._stop_all_button)

        self._next_playlist_btn = Gtk.Button(icon_name="media-skip-forward-symbolic")
        self._next_playlist_btn.add_css_class("flat")
        self._next_playlist_btn.set_tooltip_text("Next wallpaper in playlist")
        self._next_playlist_btn.connect("clicked", self._on_next_playlist_clicked)
        self._next_playlist_btn.set_visible(False)
        right_strip.append(self._next_playlist_btn)

        self._pause_button = Gtk.ToggleButton(icon_name="media-playback-pause-symbolic")
        self._pause_button.add_css_class("flat")
        self._pause_button.set_tooltip_text("Pause wallpapers (Ctrl+P)")
        self._pause_button.connect("toggled", self._on_pause_toggled)
        right_strip.append(self._pause_button)

        self._stop_button = Gtk.Button(icon_name="media-playback-stop-symbolic")
        self._stop_button.add_css_class("flat")
        self._stop_button.connect("clicked", self._on_stop_clicked)
        right_strip.append(self._stop_button)

        strip.set_end_widget(right_strip)

        self._library_strip = strip
        toolbar_view.add_top_bar(strip)

        # Main content stack
        self._stack = Gtk.Stack()
        self._stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self._stack.set_transition_duration(150)

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scrolled.set_vexpand(True)

        self._flowbox = Gtk.FlowBox()
        self._flowbox.add_css_class("wallpaper-flowbox")
        self._flowbox.set_valign(Gtk.Align.START)
        self._flowbox.set_max_children_per_line(12)
        self._flowbox.set_min_children_per_line(3)
        self._flowbox.set_column_spacing(16)
        self._flowbox.set_row_spacing(16)
        self._flowbox.set_homogeneous(True)
        self._flowbox.set_selection_mode(Gtk.SelectionMode.NONE)
        self._flowbox.set_activate_on_single_click(True)
        self._flowbox.set_filter_func(self._filter_flowbox_child)
        self._flowbox.set_sort_func(self._sort_flowbox_children)
        self._flowbox.connect("child-activated", self._on_wallpaper_activated)

        scrolled.set_child(self._flowbox)
        self._stack.add_named(scrolled, "gallery")

        empty_page = Adw.StatusPage()
        empty_page.set_icon_name("folder-pictures-symbolic")
        empty_page.set_title("No wallpapers found")
        empty_page.set_description(
            "Subscribe to items in Steam Workshop for Wallpaper Engine (App ID 431960), then rescan"
        )
        empty_actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        empty_actions.set_halign(Gtk.Align.CENTER)

        empty_refresh = Gtk.Button(label="Rescan Workshop")
        empty_refresh.add_css_class("suggested-action")
        empty_refresh.connect("clicked", lambda *_: self._refresh_wallpapers(show_toast=True))
        empty_actions.append(empty_refresh)

        empty_browse = Gtk.Button(label="Browse Steam Workshop")
        empty_browse.connect("clicked", self._on_browse_steam_workshop)
        empty_actions.append(empty_browse)

        empty_import = Gtk.Button(label="Import local media")
        empty_import.connect("clicked", self._on_import_local_media)
        empty_actions.append(empty_import)

        empty_page.set_child(empty_actions)
        self._stack.add_named(empty_page, "empty")

        no_results = Adw.StatusPage()
        no_results.set_icon_name("system-search-symbolic")
        no_results.set_title("No matching wallpapers")
        no_results.set_description("Try a different query or reset the active filter")
        reset_btn = Gtk.Button(label="Reset filters")
        reset_btn.set_halign(Gtk.Align.CENTER)
        reset_btn.connect("clicked", self._on_reset_filters)
        no_results.set_child(reset_btn)
        self._stack.add_named(no_results, "no_results")

        # Right-side Inspector SplitView
        self._split_view = Adw.OverlaySplitView()
        self._split_view.set_sidebar_position(Gtk.PackType.END)
        self._split_view.set_pin_sidebar(True)
        self._split_view.set_min_sidebar_width(284)
        self._split_view.set_max_sidebar_width(308)
        self._split_view.set_show_sidebar(False)
        self._display_overview = DisplayOverviewBar(
            on_select_monitor=self._on_overview_select_monitor
        )
        library_content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        library_content.append(self._display_overview)
        library_content.append(self._stack)
        self._split_view.set_content(library_content)
        self._split_view.set_sidebar(self._build_inspector_sidebar())

        self._inspector_toggle.bind_property(
            "active",
            self._split_view,
            "show-sidebar",
            GObject.BindingFlags.BIDIRECTIONAL | GObject.BindingFlags.SYNC_CREATE,
        )

        self._workshop_view = WorkshopView(
            on_apply_installed=self._on_workshop_apply_installed,
            on_toast=self._show_toast,
            on_delete_installed=self._on_workshop_delete_installed,
            target_monitor=self._selected_monitor,
        )

        self._root_view_stack = Gtk.Stack()
        self._root_view_stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self._root_view_stack.set_transition_duration(150)
        self._root_view_stack.add_named(self._split_view, "library")
        self._root_view_stack.add_named(self._workshop_view, "workshop")
        self._root_view_stack.set_visible_child_name("library")

        toolbar_view.set_content(self._root_view_stack)

    def _build_inspector_sidebar(self) -> Gtk.Widget:
        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scrolled.add_css_class("inspector-sidebar")

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        root.add_css_class("inspector-content")

        # Selected wallpaper preview with live status overlay
        self._inspector_preview_overlay = Gtk.Overlay()
        self._inspector_preview_overlay.add_css_class("inspector-preview")
        self._inspector_preview_overlay.set_size_request(252, 142)
        self._inspector_preview_overlay.set_overflow(Gtk.Overflow.HIDDEN)

        self._inspector_picture = Gtk.Picture()
        self._inspector_picture.set_size_request(252, 142)
        self._inspector_picture.set_content_fit(Gtk.ContentFit.FILL)
        self._inspector_picture.set_can_shrink(True)
        self._inspector_paintable = CoverThumbnailPaintable(252, 142)
        self._inspector_picture.set_paintable(self._inspector_paintable)
        self._inspector_preview_overlay.set_child(self._inspector_picture)

        self._inspector_status_chip = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self._inspector_status_chip.add_css_class("active-chip")
        self._inspector_status_chip.set_halign(Gtk.Align.START)
        self._inspector_status_chip.set_valign(Gtk.Align.START)
        status_dot = Gtk.Box()
        status_dot.add_css_class("live-dot")
        status_dot.set_valign(Gtk.Align.CENTER)
        self._inspector_status_chip.append(status_dot)
        self._inspector_status_label = Gtk.Label(label="Active")
        self._inspector_status_label.add_css_class("active-chip-label")
        self._inspector_status_chip.append(self._inspector_status_label)
        self._inspector_preview_overlay.add_overlay(self._inspector_status_chip)

        self._inspector_preview_overlay.set_visible(False)
        root.append(self._inspector_preview_overlay)

        # Identity block: title + favorite button, metadata, tags, quick actions
        identity_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        title_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self._inspector_title = Gtk.Label(label="Default settings")
        self._inspector_title.add_css_class("inspector-title")
        self._inspector_title.set_xalign(0)
        self._inspector_title.set_hexpand(True)
        self._inspector_title.set_wrap(True)
        self._inspector_title.set_lines(2)
        self._inspector_title.set_ellipsize(Pango.EllipsizeMode.END)
        title_row.append(self._inspector_title)

        self._inspector_fav_btn = Gtk.ToggleButton(icon_name="non-starred-symbolic")
        self._inspector_fav_btn.add_css_class("flat")
        self._inspector_fav_btn.set_valign(Gtk.Align.START)
        self._inspector_fav_btn.set_tooltip_text("Toggle favorite")
        self._inspector_fav_btn.connect("toggled", self._on_inspector_favorite_toggled)
        self._inspector_fav_btn.set_visible(False)
        title_row.append(self._inspector_fav_btn)
        identity_box.append(title_row)

        self._inspector_meta = Gtk.Label(label="Select a wallpaper to customize")
        self._inspector_meta.add_css_class("inspector-meta")
        self._inspector_meta.set_xalign(0)
        self._inspector_meta.set_ellipsize(Pango.EllipsizeMode.END)
        identity_box.append(self._inspector_meta)

        self._inspector_tags_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        self._inspector_tags_box.set_margin_top(4)
        self._inspector_tags_box.set_visible(False)
        identity_box.append(self._inspector_tags_box)

        self._inspector_multi_actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self._inspector_multi_actions.set_homogeneous(True)
        self._inspector_multi_actions.set_margin_top(8)
        self._inspector_multi_actions.set_visible(False)

        self._apply_all_btn = Gtk.Button(label="Apply to all")
        self._apply_all_btn.add_css_class("action-btn")
        self._apply_all_btn.set_hexpand(True)
        self._apply_all_btn.set_tooltip_text("Apply this wallpaper to all connected displays")
        self._apply_all_btn.connect("clicked", self._on_apply_to_all_clicked)
        self._inspector_multi_actions.append(self._apply_all_btn)

        self._span_btn = Gtk.Button(label="Span")
        self._span_btn.add_css_class("action-btn")
        self._span_btn.set_hexpand(True)
        self._span_btn.set_tooltip_text("Span this wallpaper across all connected displays")
        self._span_btn.connect("clicked", self._on_span_clicked)
        self._inspector_multi_actions.append(self._span_btn)
        identity_box.append(self._inspector_multi_actions)

        self._inspector_utility_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        self._inspector_utility_bar.add_css_class("inspector-utility-bar")
        self._inspector_utility_bar.set_homogeneous(True)
        self._inspector_utility_bar.set_margin_top(6)
        self._inspector_utility_bar.set_visible(False)

        open_folder_btn = Gtk.Button(icon_name="folder-open-symbolic")
        open_folder_btn.add_css_class("flat")
        open_folder_btn.set_hexpand(True)
        open_folder_btn.set_tooltip_text("Open wallpaper folder")
        open_folder_btn.connect("clicked", self._on_open_wallpaper_folder)
        self._inspector_utility_bar.append(open_folder_btn)

        self._open_workshop_btn = Gtk.Button(icon_name="web-browser-symbolic")
        self._open_workshop_btn.add_css_class("flat")
        self._open_workshop_btn.set_hexpand(True)
        self._open_workshop_btn.set_tooltip_text("Open in Steam Workshop")
        self._open_workshop_btn.connect("clicked", self._on_open_wallpaper_workshop)
        self._inspector_utility_bar.append(self._open_workshop_btn)

        self._inspector_playlist_btn = Gtk.MenuButton(icon_name="list-add-symbolic")
        self._inspector_playlist_btn.add_css_class("flat")
        self._inspector_playlist_btn.set_hexpand(True)
        self._inspector_playlist_btn.set_tooltip_text("Add or remove from playlists")
        self._inspector_playlist_popover = Gtk.Popover()
        self._inspector_playlist_popover_box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL, spacing=6
        )
        self._inspector_playlist_popover_box.set_margin_top(8)
        self._inspector_playlist_popover_box.set_margin_bottom(8)
        self._inspector_playlist_popover_box.set_margin_start(8)
        self._inspector_playlist_popover_box.set_margin_end(8)
        self._inspector_playlist_popover.set_child(self._inspector_playlist_popover_box)
        self._inspector_playlist_popover.connect("show", self._populate_inspector_playlist_popover)
        self._inspector_playlist_btn.set_popover(self._inspector_playlist_popover)
        self._inspector_playlist_btn.set_visible(False)
        self._inspector_utility_bar.append(self._inspector_playlist_btn)

        self._delete_wp_btn = Gtk.Button(icon_name="user-trash-symbolic")
        self._delete_wp_btn.add_css_class("flat")
        self._delete_wp_btn.set_hexpand(True)
        self._delete_wp_btn.set_tooltip_text("Delete wallpaper")
        self._delete_wp_btn.connect("clicked", self._on_delete_wallpaper_clicked)
        self._delete_wp_btn.set_visible(False)
        self._inspector_utility_bar.append(self._delete_wp_btn)

        identity_box.append(self._inspector_utility_bar)
        root.append(identity_box)

        # Group 1: Audio (live PipeWire/PulseAudio control)
        audio_group = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        audio_group.add_css_class("inspector-group")

        audio_heading_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        audio_heading = Gtk.Label(label="Audio")
        audio_heading.add_css_class("inspector-section-title")
        audio_heading.set_xalign(0)
        audio_heading.set_hexpand(True)
        audio_heading_row.append(audio_heading)

        self._volume_value_label = Gtk.Label(label="50%")
        self._volume_value_label.add_css_class("settings-value")
        audio_heading_row.append(self._volume_value_label)
        audio_group.append(audio_heading_row)

        self._volume_scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 100, 5)
        self._volume_scale.set_draw_value(False)
        self._volume_scale.set_hexpand(True)
        self._volume_scale.connect("value-changed", self._on_volume_changed)
        audio_group.append(self._volume_scale)

        am_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        am_lbl = Gtk.Label(label="Automute on other audio")
        am_lbl.add_css_class("settings-label")
        am_lbl.set_xalign(0)
        am_lbl.set_hexpand(True)
        self._automute_switch = Gtk.Switch()
        self._automute_switch.set_valign(Gtk.Align.CENTER)
        self._automute_switch.connect("notify::active", self._on_automute_toggled)
        am_row.append(am_lbl)
        am_row.append(self._automute_switch)
        audio_group.append(am_row)

        root.append(audio_group)

        # Group 2: Display & performance
        perf_group = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        perf_group.add_css_class("inspector-group")

        perf_heading = Gtk.Label(label="Display & performance")
        perf_heading.add_css_class("inspector-section-title")
        perf_heading.set_xalign(0)
        perf_group.append(perf_heading)

        # Frame rate segmented control
        fps_block = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        fps_lbl = Gtk.Label(label="Frame rate (FPS)")
        fps_lbl.add_css_class("settings-label")
        fps_lbl.set_xalign(0)
        fps_block.append(fps_lbl)

        fps_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        fps_row.add_css_class("segmented-control")
        first_fps: Gtk.ToggleButton | None = None
        for fps in (15, 30, 60, 120):
            btn = Gtk.ToggleButton(label=f"{fps}")
            btn.add_css_class("segmented-btn")
            btn.set_hexpand(True)
            if first_fps is None:
                first_fps = btn
            else:
                btn.set_group(first_fps)
            btn.connect("toggled", self._on_fps_toggled, fps)
            self._fps_buttons[fps] = btn
            fps_row.append(btn)
        fps_block.append(fps_row)
        perf_group.append(fps_block)

        # Scaling segmented control
        scale_block = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        scale_lbl = Gtk.Label(label="Scaling")
        scale_lbl.add_css_class("settings-label")
        scale_lbl.set_xalign(0)
        scale_block.append(scale_lbl)

        scale_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        scale_row.add_css_class("segmented-control")
        first_scale: Gtk.ToggleButton | None = None
        for mode, label in (
            ("default", "Auto"),
            ("fill", "Fill"),
            ("fit", "Fit"),
            ("stretch", "Stretch"),
        ):
            btn = Gtk.ToggleButton(label=label)
            btn.add_css_class("segmented-btn")
            btn.set_hexpand(True)
            if first_scale is None:
                first_scale = btn
            else:
                btn.set_group(first_scale)
            btn.connect("toggled", self._on_scaling_toggled, mode)
            self._scaling_buttons[mode] = btn  # type: ignore[index]
            scale_row.append(btn)
        scale_block.append(scale_row)
        perf_group.append(scale_block)

        fs_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        fs_lbl = Gtk.Label(label="Pause on fullscreen")
        fs_lbl.add_css_class("settings-label")
        fs_lbl.set_xalign(0)
        fs_lbl.set_hexpand(True)
        self._fullscreen_pause_switch = Gtk.Switch()
        self._fullscreen_pause_switch.set_valign(Gtk.Align.CENTER)
        self._fullscreen_pause_switch.connect("notify::active", self._on_fullscreen_pause_toggled)
        fs_row.append(fs_lbl)
        fs_row.append(self._fullscreen_pause_switch)
        perf_group.append(fs_row)

        # Collapsed advanced engine flags expander
        adv_expander = Gtk.Expander(label="Advanced engine flags")
        adv_expander.add_css_class("inspector-expander")
        adv_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        adv_box.set_margin_top(8)

        clamp_block = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        clamp_lbl = Gtk.Label(label="Texture clamp")
        clamp_lbl.add_css_class("settings-label")
        clamp_lbl.set_xalign(0)
        clamp_block.append(clamp_lbl)

        clamp_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        clamp_row.add_css_class("segmented-control")
        first_clamp: Gtk.ToggleButton | None = None
        for mode, label in (
            ("clamp", "Clamp"),
            ("border", "Border"),
            ("repeat", "Repeat"),
        ):
            btn = Gtk.ToggleButton(label=label)
            btn.add_css_class("segmented-btn")
            btn.set_hexpand(True)
            if first_clamp is None:
                first_clamp = btn
            else:
                btn.set_group(first_clamp)
            btn.connect("toggled", self._on_clamp_toggled, mode)
            self._clamp_buttons[mode] = btn  # type: ignore[index]
            clamp_row.append(btn)
        clamp_block.append(clamp_row)
        adv_box.append(clamp_block)

        layer_block = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        layer_lbl = Gtk.Label(label="Wayland layer")
        layer_lbl.add_css_class("settings-label")
        layer_lbl.set_xalign(0)
        layer_block.append(layer_lbl)

        layer_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        layer_row.add_css_class("segmented-control")
        first_layer: Gtk.ToggleButton | None = None
        for layer_val, label, tip in (
            ("background", "Background", "Behind desktop icons (recommended on Wayland)"),
            ("bottom", "Bottom", "Engine default bottom layer"),
        ):
            btn = Gtk.ToggleButton(label=label)
            btn.add_css_class("segmented-btn")
            btn.set_hexpand(True)
            btn.set_tooltip_text(tip)
            if first_layer is None:
                first_layer = btn
            else:
                btn.set_group(first_layer)
            btn.connect("toggled", self._on_wayland_layer_toggled, layer_val)
            self._layer_buttons[layer_val] = btn  # type: ignore[index]
            layer_row.append(btn)
        layer_block.append(layer_row)
        adv_box.append(layer_block)

        def _add_flag_switch(label_text: str, attr_name: str) -> Gtk.Switch:
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
            lbl = Gtk.Label(label=label_text)
            lbl.add_css_class("settings-label")
            lbl.set_xalign(0)
            lbl.set_hexpand(True)
            sw = Gtk.Switch()
            sw.set_valign(Gtk.Align.CENTER)
            sw.connect("notify::active", self._on_engine_flag_toggled, attr_name)
            row.append(lbl)
            row.append(sw)
            adv_box.append(row)
            return sw

        self._disable_mouse_switch = _add_flag_switch("Disable mouse", "disable_mouse")
        self._disable_parallax_switch = _add_flag_switch("Disable parallax", "disable_parallax")
        self._disable_particles_switch = _add_flag_switch("Disable particles", "disable_particles")
        self._no_audio_proc_switch = _add_flag_switch(
            "Disable audio processing", "no_audio_processing"
        )

        adv_expander.set_child(adv_box)
        perf_group.append(adv_expander)

        root.append(perf_group)

        # Group 2b: Wallpaper-specific properties (from project.json, passed via --set-property)
        self._props_group = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self._props_group.add_css_class("inspector-group")
        self._props_group.set_visible(False)

        props_heading = Gtk.Label(label="Wallpaper properties")
        props_heading.add_css_class("inspector-section-title")
        props_heading.set_xalign(0)
        self._props_group.append(props_heading)

        self._props_list_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self._props_group.append(self._props_list_box)
        root.append(self._props_group)

        # Group 3: Session (Autostart & last-state restoration)
        session_group = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        session_group.add_css_class("inspector-group")

        session_heading = Gtk.Label(label="Session")
        session_heading.add_css_class("inspector-section-title")
        session_heading.set_xalign(0)
        session_group.append(session_heading)

        autostart_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        autostart_lbl = Gtk.Label(label="Autostart wallpapers on login")
        autostart_lbl.add_css_class("settings-label")
        autostart_lbl.set_xalign(0)
        autostart_lbl.set_hexpand(True)
        self._autostart_switch = Gtk.Switch()
        self._autostart_switch.set_valign(Gtk.Align.CENTER)
        self._autostart_switch.set_tooltip_text(
            "Starts only your active wallpapers in the background on login (no window)"
        )
        self._autostart_switch.connect("notify::active", self._on_autostart_toggled)
        autostart_row.append(autostart_lbl)
        autostart_row.append(self._autostart_switch)
        session_group.append(autostart_row)

        tray_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        tray_lbl = Gtk.Label(label="Keep running in tray")
        tray_lbl.add_css_class("settings-label")
        tray_lbl.set_xalign(0)
        tray_lbl.set_hexpand(True)
        self._tray_switch = Gtk.Switch()
        self._tray_switch.set_valign(Gtk.Align.CENTER)
        self._tray_switch.set_sensitive(self._tray_active)
        self._tray_switch.set_tooltip_text(
            "Hide to the system tray when closing the window"
            if self._tray_active
            else "No system tray (StatusNotifierWatcher) detected in this session"
        )
        self._tray_switch.connect("notify::active", self._on_tray_switch_toggled)
        tray_row.append(tray_lbl)
        tray_row.append(self._tray_switch)
        session_group.append(tray_row)

        # Collapsed auto-pause rules expander
        auto_pause_expander = Gtk.Expander(label="Auto-pause rules")
        auto_pause_expander.add_css_class("inspector-expander")
        ap_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        ap_box.set_margin_top(6)

        def _add_ap_switch(label_text: str, attr_name: str) -> Gtk.Switch:
            r = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
            l = Gtk.Label(label=label_text)
            l.add_css_class("settings-label")
            l.set_xalign(0)
            l.set_hexpand(True)
            sw = Gtk.Switch()
            sw.set_valign(Gtk.Align.CENTER)
            sw.connect("notify::active", self._on_auto_pause_switch_toggled, attr_name)
            r.append(l)
            r.append(sw)
            ap_box.append(r)
            return sw

        self._ap_battery_switch = _add_ap_switch("Pause on battery", "pause_on_battery")
        self._ap_power_saver_switch = _add_ap_switch(
            "Pause on power saver", "pause_on_power_saver"
        )
        self._ap_gamemode_switch = _add_ap_switch(
            "Pause during GameMode", "pause_on_gamemode"
        )

        ap_apps_lbl = Gtk.Label(label="Pause on apps (comma-separated)")
        ap_apps_lbl.add_css_class("settings-label")
        ap_apps_lbl.set_xalign(0)
        ap_box.append(ap_apps_lbl)

        ap_apps_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self._ap_apps_entry = Gtk.Entry()
        self._ap_apps_entry.set_hexpand(True)
        self._ap_apps_entry.set_placeholder_text("blender, obs")
        self._ap_apps_entry.connect("activate", self._on_auto_pause_apps_saved)
        ap_apps_row.append(self._ap_apps_entry)

        ap_save_btn = Gtk.Button(icon_name="emblem-ok-symbolic")
        ap_save_btn.add_css_class("flat")
        ap_save_btn.set_tooltip_text("Save app pause rules")
        ap_save_btn.connect("clicked", self._on_auto_pause_apps_saved)
        ap_apps_row.append(ap_save_btn)
        ap_box.append(ap_apps_row)

        auto_pause_expander.set_child(ap_box)
        session_sep_1 = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL)
        session_sep_1.add_css_class("inspector-sep")
        session_group.append(session_sep_1)
        session_group.append(auto_pause_expander)

        session_sep_2 = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL)
        session_sep_2.add_css_class("inspector-sep")
        session_group.append(session_sep_2)

        setup_btn = Gtk.Button(label="Setup & paths…")
        setup_btn.add_css_class("action-btn")
        setup_btn.add_css_class("flat")
        setup_btn.set_halign(Gtk.Align.START)
        setup_btn.set_tooltip_text("Configure linux-wallpaperengine binary and Steam Workshop folders")
        setup_btn.connect("clicked", self._on_open_setup_assistant)
        session_group.append(setup_btn)

        browse_ws_btn = Gtk.Button(label="Browse Steam Workshop…")
        browse_ws_btn.add_css_class("action-btn")
        browse_ws_btn.add_css_class("flat")
        browse_ws_btn.set_halign(Gtk.Align.START)
        browse_ws_btn.set_tooltip_text("Open Wallpaper Engine Workshop in Steam or your browser")
        browse_ws_btn.connect("clicked", self._on_browse_steam_workshop)
        session_group.append(browse_ws_btn)

        import_btn = Gtk.Button(label="Import local media…")
        import_btn.add_css_class("action-btn")
        import_btn.add_css_class("flat")
        import_btn.set_halign(Gtk.Align.START)
        import_btn.set_tooltip_text("Import a local video, GIF, or image file as a wallpaper")
        import_btn.connect("clicked", self._on_import_local_media)
        session_group.append(import_btn)

        root.append(session_group)

        # Footer actions
        actions_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self._inspector_stop_btn = Gtk.Button(label="Stop")
        self._inspector_stop_btn.add_css_class("action-btn")
        self._inspector_stop_btn.set_hexpand(True)
        self._inspector_stop_btn.connect("clicked", self._on_stop_clicked)
        self._inspector_stop_btn.set_visible(False)
        actions_row.append(self._inspector_stop_btn)

        self._reset_override_btn = Gtk.Button(label="Reset")
        self._reset_override_btn.add_css_class("action-btn")
        self._reset_override_btn.add_css_class("flat")
        self._reset_override_btn.set_tooltip_text("Reset this wallpaper to default settings")
        self._reset_override_btn.connect("clicked", self._on_reset_wallpaper_settings)
        self._reset_override_btn.set_visible(False)
        actions_row.append(self._reset_override_btn)

        root.append(actions_row)

        scrolled.set_child(root)
        return scrolled

    def _setup_shortcuts(self) -> None:
        app = self.get_application()
        shortcuts = [
            ("focus-search", ["<Control>f"], self._on_focus_search),
            ("rescan-workshop", ["<Control>r"], lambda *_: self._refresh_wallpapers(show_toast=True)),
            ("toggle-mute", ["<Control>m"], self._on_shortcut_mute),
            ("toggle-pause", ["<Control>p"], self._on_shortcut_pause),
            ("random-wallpaper", ["<Control><Shift>r"], self._on_random_wallpaper),
            ("open-playlists", ["<Control>l"], self._on_open_playlists_dialog),
            ("open-profiles", ["<Control><Shift>p"], self._on_open_profiles_dialog),
            ("toggle-workshop", ["<Control><Shift>w"], self._on_shortcut_workshop),
            ("import-local", [], self._on_import_local_media),
            ("open-setup", [], self._on_open_setup_assistant),
            ("show-shortcuts", ["<Control>question"], self._on_show_shortcuts),
            ("quit-app", ["<Control>q"], self._on_quit_app),
        ]
        for name, accels, callback in shortcuts:
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", callback)
            self.add_action(action)
            if app is not None and accels:
                app.set_accels_for_action(f"win.{name}", accels)

    def _on_show_shortcuts(self, *_args: object) -> None:
        if not hasattr(Adw, "ShortcutsDialog"):
            return
        dlg = Adw.ShortcutsDialog()
        nav = Adw.ShortcutsSection(title="Navigation")
        nav.add(Adw.ShortcutsItem(title="Focus search", accelerator="<Control>f"))
        nav.add(Adw.ShortcutsItem(title="Switch Library / Workshop", accelerator="<Control><Shift>w"))
        nav.add(Adw.ShortcutsItem(title="Rescan library", accelerator="<Control>r"))
        nav.add(Adw.ShortcutsItem(title="Keyboard shortcuts", accelerator="<Control>question"))
        dlg.add(nav)

        playback = Adw.ShortcutsSection(title="Playback")
        playback.add(Adw.ShortcutsItem(title="Toggle mute", accelerator="<Control>m"))
        playback.add(Adw.ShortcutsItem(title="Pause / resume", accelerator="<Control>p"))
        playback.add(Adw.ShortcutsItem(title="Random wallpaper", accelerator="<Control><Shift>r"))
        dlg.add(playback)

        org = Adw.ShortcutsSection(title="Organization")
        org.add(Adw.ShortcutsItem(title="Playlists & rotation", accelerator="<Control>l"))
        org.add(Adw.ShortcutsItem(title="Profiles & presets", accelerator="<Control><Shift>p"))
        org.add(Adw.ShortcutsItem(title="Quit", accelerator="<Control>q"))
        dlg.add(org)
        dlg.present(self)

    def _on_shortcut_mute(self, *_args: object) -> None:
        self._mute_button.set_active(not self._mute_button.get_active())

    def _on_shortcut_pause(self, *_args: object) -> None:
        if self._engine_running:
            self._pause_button.set_active(not self._pause_button.get_active())

    def _on_shortcut_workshop(self, *_args: object) -> None:
        if self._ws_view_btn.get_active():
            self._lib_view_btn.set_active(True)
        else:
            self._ws_view_btn.set_active(True)

    def _on_view_mode_toggled(self, button: Gtk.ToggleButton, mode: str) -> None:
        if not button.get_active():
            return
        is_lib = mode == "library"
        self._root_view_stack.set_visible_child_name(mode)
        self._library_strip.set_visible(is_lib)
        self._search_entry.set_visible(is_lib)
        self._inspector_toggle.set_visible(is_lib)
        if not is_lib:
            self._workshop_view.set_target_monitor(self._selected_monitor)
            self._workshop_view.set_installed_ids(set(self._wallpapers_by_id.keys()))
            self._workshop_view.ensure_loaded()

    def _on_workshop_apply_installed(self, wallpaper_id: str) -> None:
        ok, msg = self._remote_apply_wallpaper(wallpaper_id, self._selected_monitor)
        if not ok:
            self._show_toast(msg)

    def _on_focus_search(self, *_args: object) -> None:
        self._search_entry.grab_focus()

    def _rebuild_monitor_selector(self) -> None:
        while (child := self._monitor_box.get_first_child()) is not None:
            self._monitor_box.remove(child)
        self._monitor_buttons.clear()
        self._monitor_dots.clear()

        monitors = self._monitors or [Monitor(name=self._selected_monitor, is_primary=True)]
        names = [m.name for m in monitors]
        if self._selected_monitor not in names:
            self._selected_monitor = self._default_monitor_name()

        first_btn: Gtk.ToggleButton | None = None
        for mon in monitors:
            btn = Gtk.ToggleButton()
            btn.add_css_class("segmented-btn")
            if mon.description:
                btn.set_tooltip_text(f"{mon.name} — {mon.description}")
            else:
                btn.set_tooltip_text(f"Target display {mon.name}")

            box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            dot = Gtk.Box()
            dot.add_css_class("live-dot")
            dot.set_valign(Gtk.Align.CENTER)
            dot.set_visible(False)
            box.append(dot)

            icon = Gtk.Image.new_from_icon_name("video-display-symbolic")
            icon.set_pixel_size(14)
            icon.set_opacity(0.70)
            box.append(icon)

            lbl = Gtk.Label(label=mon.name)
            box.append(lbl)
            btn.set_child(box)

            if first_btn is None:
                first_btn = btn
            else:
                btn.set_group(first_btn)

            if mon.name == self._selected_monitor:
                btn.set_active(True)

            btn.connect("toggled", self._on_monitor_toggled, mon.name)
            self._monitor_buttons[mon.name] = btn
            self._monitor_dots[mon.name] = dot
            self._monitor_box.append(btn)

        self._rebuild_audio_source_selector(monitors)

    def _rebuild_audio_source_selector(self, monitors: list[Monitor]) -> None:
        while (child := self._audio_source_box.get_first_child()) is not None:
            self._audio_source_box.remove(child)
        self._audio_source_buttons.clear()

        names = [m.name for m in monitors]
        if self._config.audio_monitor and self._config.audio_monitor not in names:
            self._config.audio_monitor = ""

        icon = Gtk.Image.new_from_icon_name("audio-volume-high-symbolic")
        icon.set_pixel_size(14)
        icon.set_opacity(0.65)
        icon.set_margin_start(6)
        icon.set_margin_end(4)
        self._audio_source_icon = icon
        self._audio_source_box.append(icon)

        options: list[tuple[str, str]] = [("", "Off")] + [(m.name, m.name) for m in monitors]
        first_btn: Gtk.ToggleButton | None = None
        for key, label in options:
            btn = Gtk.ToggleButton(label=label)
            btn.add_css_class("segmented-btn")
            if key == "":
                btn.set_tooltip_text("Mute audio on all displays")
            else:
                btn.set_tooltip_text(f"Play audio only from {key}")
            if first_btn is None:
                first_btn = btn
            else:
                btn.set_group(first_btn)
            if key == self._config.audio_monitor:
                btn.set_active(True)
            btn.connect("toggled", self._on_audio_source_toggled, key)
            self._audio_source_buttons[key] = btn
            self._audio_source_box.append(btn)

    def _on_workshop_fs_change(self) -> None:
        self._refresh_wallpapers(show_toast=False, auto_triggered=True)

    def _on_import_local_media(self, *_args: object) -> None:
        dialog = Gtk.FileDialog(title="Import local video, GIF, or image")
        media_filter = Gtk.FileFilter()
        media_filter.set_name("Supported media (Video, GIF, Image)")
        for ext in sorted(SUPPORTED_MEDIA_EXTENSIONS):
            media_filter.add_pattern(f"*{ext}")
            media_filter.add_pattern(f"*{ext.upper()}")
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(media_filter)
        dialog.set_filters(filters)
        dialog.set_default_filter(media_filter)
        dialog.open(self, None, self._on_import_file_selected)

    def _on_import_file_selected(
        self, dialog: Gtk.FileDialog, result: Gio.AsyncResult
    ) -> None:
        try:
            gfile = dialog.open_finish(result)
        except Exception:
            return
        if gfile is None:
            return
        path_str = gfile.get_path()
        if not path_str:
            return
        self._show_toast("Importing media…")

        def worker() -> None:
            try:
                wp = import_local_media(Path(path_str))
            except Exception as exc:
                GLib.idle_add(self._on_import_done, None, str(exc))
                return
            GLib.idle_add(self._on_import_done, wp, None)

        threading.Thread(target=worker, daemon=True).start()

    def _on_import_done(self, wp: Wallpaper | None, error: str | None) -> bool:
        if error:
            self._show_toast(f"Import failed: {error}")
            return False
        if wp is not None:
            self._show_toast(f"Imported {wp.title}")
            self._refresh_wallpapers(show_toast=False)
        return False

    def _on_delete_wallpaper_clicked(self, *_args: object) -> None:
        active_id = self._active_wallpaper_for(self._selected_monitor)
        wp = self._wallpapers_by_id.get(active_id) if active_id else None
        if wp is not None:
            self._confirm_delete_wallpaper(wp)

    def _on_workshop_delete_installed(self, wallpaper_id: str) -> None:
        wp = self._wallpapers_by_id.get(wallpaper_id)
        if wp is None:
            self._show_toast("Wallpaper not found in library")
            return
        self._confirm_delete_wallpaper(wp)

    def _confirm_delete_wallpaper(self, wp: Wallpaper) -> None:
        if not can_delete_wallpaper(wp, custom_dirs=self._config.custom_workshop_dirs):
            self._show_toast("This wallpaper cannot be deleted from the app")
            return
        is_local = is_local_wallpaper(wp)
        is_workshop = not is_local and wp.id.isdigit()
        if is_local:
            body = "This permanently removes the imported local wallpaper files from disk."
        elif is_workshop:
            body = (
                "This removes the wallpaper files from disk. If you are still subscribed "
                "in Steam Workshop, Steam may download it again."
            )
        else:
            body = "This permanently removes the wallpaper folder from disk."

        dlg = Adw.AlertDialog.new(f"Delete '{wp.title}'?", body)
        dlg.add_response("cancel", "Cancel")
        if is_workshop:
            dlg.add_response("steam", "Open in Steam")
        dlg.add_response("delete", "Delete files" if is_workshop else "Delete")
        dlg.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)
        dlg.set_default_response("cancel")
        dlg.set_close_response("cancel")
        dlg.connect("response", self._on_delete_wallpaper_response, wp)
        dlg.present(self)

    def _on_delete_wallpaper_response(
        self, _dlg: Adw.AlertDialog, response: str, wp: Wallpaper
    ) -> None:
        if response == "steam":
            if not open_steam_workshop(wp.id):
                self._show_toast("Could not open Steam Workshop")
            return
        if response != "delete":
            return

        was_span = self._config.span_mode and self._config.span_wallpaper_id == wp.id
        if was_span:
            self._engine.stop()
            self._config.active_wallpapers.clear()
            self._config.audio_monitor = ""
            self._config.span_mode = False
            self._config.span_wallpaper_id = ""
        else:
            affected = [m for m, wid in self._config.active_wallpapers.items() if wid == wp.id]
            for mon in affected:
                self._engine.stop_monitor(mon)
                self._config.active_wallpapers.pop(mon, None)
                if self._config.audio_monitor == mon:
                    self._config.audio_monitor = ""
            if self._config.span_wallpaper_id == wp.id:
                self._config.span_mode = False
                self._config.span_wallpaper_id = ""
        if not self._config.active_wallpapers:
            self._engine_running = False
            self._pause_arbiter.clear_all()

        if delete_wallpaper(wp, custom_dirs=self._config.custom_workshop_dirs):
            if wp.id in self._config.favorites:
                self._config.favorites.remove(wp.id)
            self._config.wallpaper_settings.pop(wp.id, None)
            self._props_cache.pop(wp.id, None)
            if self._inspector_wp_id == wp.id:
                self._inspector_wp_id = None
            if self._rendered_props_wp_id == wp.id:
                self._rendered_props_wp_id = None
            for pl in self._config.playlists:
                if wp.id in pl.wallpaper_ids:
                    pl.wallpaper_ids = [w for w in pl.wallpaper_ids if w != wp.id]
            save_config(self._config)
            self._show_toast(f"Deleted {wp.title}")
            self._refresh_wallpapers(show_toast=False)
        else:
            self._show_toast("Could not delete wallpaper")

    def _on_browse_steam_workshop(self, *_args: object) -> None:
        self._ws_view_btn.set_active(True)

    def _refresh_wallpapers(
        self, show_toast: bool = False, *, auto_triggered: bool = False
    ) -> None:
        self._scan_seq += 1
        seq = self._scan_seq
        custom_dirs = list(self._config.custom_workshop_dirs)

        def worker() -> None:
            monitors = detect_monitors()
            workshop_dirs = get_workshop_dirs(custom_dirs)
            wallpapers = scan_wallpapers(custom_dirs)
            running = self._engine.is_running()
            has_binary = self._engine.binary is not None
            GLib.idle_add(
                self._on_scan_complete,
                seq,
                monitors,
                workshop_dirs,
                wallpapers,
                running,
                has_binary,
                show_toast,
                auto_triggered,
            )

        threading.Thread(target=worker, daemon=True).start()

    def _on_scan_complete(
        self,
        seq: int,
        monitors: list[Monitor],
        workshop_dirs: list[Path],
        wallpapers: list[Wallpaper],
        running: bool,
        has_binary: bool,
        show_toast: bool,
        auto_triggered: bool,
    ) -> bool:
        if seq != self._scan_seq:
            return False

        old_sig = {wp.id: wp.title for wp in self._wallpapers}
        new_sig = {wp.id: wp.title for wp in wallpapers}
        added_count = len(set(new_sig) - set(old_sig))
        changed = new_sig != old_sig

        self._monitors = monitors
        monitor_names = [m.name for m in monitors]
        is_first_scan = not auto_triggered and not self._initial_restore_checked
        if is_first_scan:
            self._initial_restore_checked = True
            if self._config.last_selected_monitor in monitor_names:
                self._selected_monitor = self._config.last_selected_monitor

        self._rebuild_monitor_selector()
        self._engine_running = running
        self._engine_banner.set_revealed(not has_binary)
        self._watcher.start(workshop_dirs)

        if not auto_triggered or changed:
            self._wallpapers = wallpapers
            self._wallpapers_by_id = {wp.id: wp for wp in self._wallpapers}
            self._update_filter_counts()
            self._rebuild_gallery()
            self._workshop_view.set_installed_ids(set(self._wallpapers_by_id.keys()))

        # Automatically restore the last saved session when opening the GUI if nothing is running yet
        restored_on_open = False
        if is_first_scan and not running and has_binary:
            if (
                self._config.span_mode
                and self._config.span_wallpaper_id in self._wallpapers_by_id
                and len(self._monitors) >= 2
            ):
                restored_on_open = True
                self._apply_span_wallpaper(
                    self._wallpapers_by_id[self._config.span_wallpaper_id],
                    show_toast=True,
                    custom_toast="Restored last session (Span)",
                )
            elif self._config.active_wallpapers:
                connected_set = set(monitor_names)
                assignments: dict[str, Wallpaper] = {}
                for mon, wid in self._config.active_wallpapers.items():
                    if connected_set and mon not in connected_set:
                        continue
                    wp = self._wallpapers_by_id.get(wid)
                    if wp is not None:
                        assignments[mon] = wp
                if not assignments and not connected_set:
                    for mon, wid in self._config.active_wallpapers.items():
                        wp = self._wallpapers_by_id.get(wid)
                        if wp is not None:
                            assignments[mon] = wp
                if assignments:
                    restored_on_open = True
                    self._engine_running = True
                    self._sync_active_indicators()
                    self._apply_async(
                        assignments,
                        self._current_settings(),
                        toast_on_success="Restored last session",
                    )

        self._sync_active_indicators()
        self._sync_playlist_timers()

        if not auto_triggered and self._active_wallpaper_for(self._selected_monitor):
            self._split_view.set_show_sidebar(True)

        if auto_triggered and changed:
            if added_count > 0:
                self._show_toast(f"Workshop updated · +{added_count} new")
            else:
                self._show_toast("Workshop updated")
        elif show_toast and not restored_on_open:
            self._show_toast(f"{len(self._wallpapers)} wallpapers indexed")
        return False

    def _update_filter_counts(self) -> None:
        fav_set = set(self._config.favorites)
        counts = {
            "all": len(self._wallpapers),
            "favorites": 0,
            "scene": 0,
            "video": 0,
            "web": 0,
            "other": 0,
        }
        for wp in self._wallpapers:
            if wp.id in fav_set:
                counts["favorites"] += 1
            if wp.wallpaper_type in ("scene", "video", "web"):
                counts[wp.wallpaper_type] += 1
            else:
                counts["other"] += 1

        for key, count_lbl in self._filter_count_labels.items():
            count_lbl.set_label(str(counts[key]))

        self._filter_buttons["other"].set_visible(counts["other"] > 0)
        if self._active_filter == "other" and counts["other"] == 0:
            self._filter_buttons["all"].set_active(True)
            self._active_filter = "all"

    def _rebuild_gallery(self) -> None:
        while (child := self._flowbox.get_first_child()) is not None:
            self._flowbox.remove(child)
        self._cards_by_id.clear()

        if not self._wallpapers:
            self._stack.set_visible_child_name("empty")
            return

        active_id = self._active_wallpaper_for(self._selected_monitor)
        fav_set = set(self._config.favorites)
        for wp in self._wallpapers:
            card = WallpaperCard(
                wp,
                is_active=(wp.id == active_id),
                is_favorite=(wp.id in fav_set),
                on_context_menu=self._on_card_context_menu,
            )
            self._cards_by_id[wp.id] = card
            self._flowbox.append(card)

        self._flowbox.invalidate_sort()
        self._apply_filters()

    def _on_card_context_menu(
        self, wp: Wallpaper, card: WallpaperCard, x: float, y: float
    ) -> None:
        popover = Gtk.Popover()
        popover.set_has_arrow(False)
        popover.set_parent(card)
        rect = Gdk.Rectangle()
        rect.x = int(x)
        rect.y = int(y)
        rect.width = 1
        rect.height = 1
        popover.set_pointing_to(rect)
        popover.connect("closed", lambda p: p.unparent())

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        box.add_css_class("card-context-menu")

        def add_item(
            label: str,
            icon_name: str,
            callback: object,
            *,
            destructive: bool = False,
        ) -> None:
            btn = Gtk.Button()
            btn.add_css_class("flat")
            btn.add_css_class("card-context-item")
            if destructive:
                btn.add_css_class("card-context-destructive")
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            img = Gtk.Image.new_from_icon_name(icon_name)
            img.set_pixel_size(14)
            lbl = Gtk.Label(label=label)
            lbl.set_xalign(0)
            lbl.set_hexpand(True)
            row.append(img)
            row.append(lbl)
            btn.set_child(row)

            def _on_clicked(_b: Gtk.Button) -> None:
                popover.popdown()
                callback()  # type: ignore[operator]

            btn.connect("clicked", _on_clicked)
            box.append(btn)

        add_item(
            f"Apply to {self._selected_monitor}",
            "media-playback-start-symbolic",
            lambda: self._apply_wallpaper_to_monitor(wp, self._selected_monitor),
        )
        is_fav = wp.id in self._config.favorites
        add_item(
            "Remove from favorites" if is_fav else "Add to favorites",
            "non-starred-symbolic" if is_fav else "starred-symbolic",
            lambda: self._set_wallpaper_favorite(wp.id, not is_fav),
        )
        add_item(
            "Open folder",
            "folder-open-symbolic",
            lambda: self._open_wallpaper_path(wp),
        )
        if wp.id.isdigit():
            add_item(
                "Open in Steam Workshop",
                "web-browser-symbolic",
                lambda: self._open_workshop_id(wp.id),
            )
        if can_delete_wallpaper(wp, custom_dirs=self._config.custom_workshop_dirs):
            sep = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL)
            sep.set_margin_top(2)
            sep.set_margin_bottom(2)
            box.append(sep)
            add_item(
                "Delete wallpaper…",
                "user-trash-symbolic",
                lambda: self._confirm_delete_wallpaper(wp),
                destructive=True,
            )

        popover.set_child(box)
        popover.popup()

    def _apply_wallpaper_to_monitor(self, wp: Wallpaper, monitor: str) -> None:
        assignments = self._running_assignments()
        assignments[monitor] = wp
        settings = self._config.effective_settings(wp.id)

        self._engine_running = True
        self._config.span_mode = False
        self._config.span_wallpaper_id = ""
        self._config.active_wallpapers = {m: w.id for m, w in assignments.items()}
        if not self._config.audio_monitor and not settings.silent:
            self._config.audio_monitor = monitor
        save_config(self._config)
        self._sync_active_indicators()
        self._split_view.set_show_sidebar(True)

        self._apply_async(
            assignments,
            settings,
            toast_on_success=f"Applied {wp.title} to {monitor}",
            only_monitor=monitor,
        )

    def _set_wallpaper_favorite(self, wp_id: str, is_fav: bool) -> None:
        if is_fav and wp_id not in self._config.favorites:
            self._config.favorites.append(wp_id)
        elif not is_fav and wp_id in self._config.favorites:
            self._config.favorites.remove(wp_id)
        card = self._cards_by_id.get(wp_id)
        if card is not None:
            card.set_favorite(is_fav)
        if wp_id == self._active_wallpaper_for(self._selected_monitor):
            self._syncing_settings_ui = True
            self._inspector_fav_btn.set_active(is_fav)
            self._inspector_fav_btn.set_icon_name(
                "starred-symbolic" if is_fav else "non-starred-symbolic"
            )
            self._syncing_settings_ui = False
        save_config(self._config)
        self._update_filter_counts()
        self._flowbox.invalidate_sort()
        self._apply_filters()

    def _open_wallpaper_path(self, wp: Wallpaper) -> None:
        try:
            Gio.AppInfo.launch_default_for_uri(wp.path.as_uri(), None)
        except Exception as exc:
            self._show_toast(f"Could not open folder: {exc}")

    def _open_workshop_id(self, wid: str) -> None:
        if not open_steam_workshop(wid):
            self._show_toast("Could not open Steam Workshop")

    def _sort_flowbox_children(
        self, child_a: Gtk.FlowBoxChild, child_b: Gtk.FlowBoxChild
    ) -> int:
        card_a = child_a.get_child()
        card_b = child_b.get_child()
        if not isinstance(card_a, WallpaperCard) or not isinstance(card_b, WallpaperCard):
            return 0
        wp_a = card_a.wallpaper
        wp_b = card_b.wallpaper
        mode = self._config.sort_mode
        if mode == "title_desc":
            ta, tb = wp_a.title.lower(), wp_b.title.lower()
            return -1 if ta > tb else (1 if ta < tb else 0)
        if mode == "newest":
            if wp_a.mtime != wp_b.mtime:
                return -1 if wp_a.mtime > wp_b.mtime else 1
        elif mode == "favorites":
            fav_set = set(self._config.favorites)
            fa = wp_a.id in fav_set
            fb = wp_b.id in fav_set
            if fa != fb:
                return -1 if fa else 1
        ta, tb = wp_a.title.lower(), wp_b.title.lower()
        return -1 if ta < tb else (1 if ta > tb else 0)

    def _matches_active_filter(self, wp: Wallpaper) -> bool:
        if self._active_filter == "all":
            type_ok = True
        elif self._active_filter == "favorites":
            type_ok = wp.id in self._config.favorites
        elif self._active_filter == "other":
            type_ok = wp.wallpaper_type not in ("scene", "video", "web")
        else:
            type_ok = wp.wallpaper_type == self._active_filter
        return type_ok and wp.matches_query(self._search_query)

    def _filter_flowbox_child(self, child: Gtk.FlowBoxChild) -> bool:
        card = child.get_child()
        if not isinstance(card, WallpaperCard):
            return False
        return self._matches_active_filter(card.wallpaper)

    def _apply_filters(self) -> None:
        if not self._wallpapers:
            self._stack.set_visible_child_name("empty")
            return

        self._flowbox.invalidate_filter()
        has_matches = any(self._matches_active_filter(wp) for wp in self._wallpapers)
        self._stack.set_visible_child_name("gallery" if has_matches else "no_results")

    def _active_wallpaper_for(self, monitor: str) -> str | None:
        if not self._engine_running:
            return None
        return self._config.active_wallpapers.get(monitor)

    def _running_assignments(self) -> dict[str, Wallpaper]:
        if not self._engine_running:
            return {}
        result: dict[str, Wallpaper] = {}
        for mon, wid in self._config.active_wallpapers.items():
            wp = self._wallpapers_by_id.get(wid)
            if wp is not None:
                result[mon] = wp
        return result

    def _sync_active_indicators(self) -> None:
        active_id = self._active_wallpaper_for(self._selected_monitor)
        for wid, card in self._cards_by_id.items():
            card.set_active(wid == active_id)

        running_monitors: set[str] = set()
        if self._engine_running:
            for mon, wid in self._config.active_wallpapers.items():
                if wid in self._wallpapers_by_id:
                    running_monitors.add(mon)

        for mon, dot in self._monitor_dots.items():
            dot.set_visible(mon in running_monitors)

        selected_has_wp = self._selected_monitor in running_monitors
        paused = self._engine.is_paused()
        pause_reason = self._pause_arbiter.summary_label() if paused else ""
        self._pause_button.set_sensitive(self._engine_running)
        self._syncing_settings_ui = True
        self._pause_button.set_active(paused)
        self._pause_button.set_icon_name(
            "media-playback-start-symbolic" if paused else "media-playback-pause-symbolic"
        )
        if paused and pause_reason and pause_reason != "Manual":
            self._pause_button.set_tooltip_text(
                f"Paused by {pause_reason} — click to toggle manual pause (Ctrl+P)"
            )
        else:
            self._pause_button.set_tooltip_text(
                "Resume wallpapers (Ctrl+P)" if paused else "Pause wallpapers (Ctrl+P)"
            )
        self._syncing_settings_ui = False

        self._stop_button.set_sensitive(self._engine_running)
        if selected_has_wp:
            self._stop_button.set_tooltip_text(f"Stop wallpaper on {self._selected_monitor}")
            self._inspector_stop_btn.set_label(f"Stop on {self._selected_monitor}")
            self._inspector_stop_btn.set_visible(True)
        else:
            self._stop_button.set_tooltip_text("Stop active wallpaper")
            self._inspector_stop_btn.set_visible(False)

        self._stop_all_button.set_visible(len(running_monitors) > 1)
        active_pl_name = self._config.active_playlists.get(self._selected_monitor)
        self._next_playlist_btn.set_visible(bool(active_pl_name))

        if running_monitors:
            n = len(running_monitors)
            suffix = "display active" if n == 1 else "displays active"
            label = f"{n} {suffix}"
            if active_pl_name:
                label += f" · {active_pl_name}"
            if self._config.span_mode:
                label += " · Span"
            if paused:
                label += f" · Paused ({pause_reason})" if pause_reason else " · Paused"
            self._status_summary.set_label(label)
        else:
            self._status_summary.set_label(f"{len(self._wallpapers)} wallpapers")

        self._sync_settings_ui()
        self._update_display_overview()
        self._update_tray_state()

    def _current_settings(self) -> WallpaperSettings:
        active_id = self._active_wallpaper_for(self._selected_monitor)
        return self._config.effective_settings(active_id)

    def _target_settings_object(self) -> WallpaperSettings:
        """Auto-save settings per wallpaper when a wallpaper is active on the selected display."""
        active_id = self._active_wallpaper_for(self._selected_monitor)
        if active_id:
            if active_id not in self._config.wallpaper_settings:
                d = self._config.default_settings
                self._config.wallpaper_settings[active_id] = replace(d, properties=dict(d.properties))
            return self._config.wallpaper_settings[active_id]
        return self._config.default_settings

    def _update_inspector_preview(self, wp: Wallpaper | None) -> None:
        wp_id = wp.id if wp else None
        if wp_id == self._inspector_wp_id:
            return
        self._inspector_wp_id = wp_id

        if wp is None or wp.preview_path is None:
            self._inspector_preview_overlay.set_visible(False)
            self._inspector_paintable.set_texture(None)
            return

        self._inspector_preview_overlay.set_visible(True)
        preview_path = wp.preview_path

        def _load() -> None:
            try:
                pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(preview_path), 504, 284, True)
                if pixbuf is not None:
                    GLib.idle_add(self._apply_inspector_pixbuf, wp_id, pixbuf)
            except Exception:
                return

        threading.Thread(target=_load, daemon=True).start()

    def _apply_inspector_pixbuf(self, wp_id: str | None, pixbuf: GdkPixbuf.Pixbuf) -> bool:
        if self._inspector_wp_id == wp_id:
            self._inspector_paintable.set_texture(Gdk.Texture.new_for_pixbuf(pixbuf))
        return False

    def _update_inspector_tags(self, wp: Wallpaper | None) -> None:
        while (child := self._inspector_tags_box.get_first_child()) is not None:
            self._inspector_tags_box.remove(child)
        if wp is None or not wp.tags:
            self._inspector_tags_box.set_visible(False)
            return
        for tag in wp.tags[:3]:
            lbl = Gtk.Label(label=tag)
            lbl.add_css_class("inspector-tag")
            self._inspector_tags_box.append(lbl)
        self._inspector_tags_box.set_visible(True)

    def _sync_settings_ui(self) -> None:
        self._syncing_settings_ui = True
        try:
            active_id = self._active_wallpaper_for(self._selected_monitor)
            active_wp = self._wallpapers_by_id.get(active_id) if active_id else None
            has_override = bool(active_id and active_id in self._config.wallpaper_settings)

            self._update_inspector_preview(active_wp)
            self._update_inspector_tags(active_wp)
            self._reset_override_btn.set_visible(has_override)

            if active_wp is not None:
                self._inspector_title.set_label(active_wp.title)
                self._inspector_meta.set_label(f"{active_wp.display_type} · {active_wp.id}")
                self._inspector_status_label.set_label(f"Active on {self._selected_monitor}")
                self._inspector_status_chip.set_visible(True)
                is_fav = active_wp.id in self._config.favorites
                self._inspector_fav_btn.set_visible(True)
                self._inspector_fav_btn.set_active(is_fav)
                self._inspector_fav_btn.set_icon_name(
                    "starred-symbolic" if is_fav else "non-starred-symbolic"
                )
                self._inspector_multi_actions.set_visible(len(self._monitors) > 1)
                self._inspector_utility_bar.set_visible(True)
                self._open_workshop_btn.set_visible(active_wp.id.isdigit())
                self._inspector_playlist_btn.set_visible(bool(self._config.playlists))
                self._delete_wp_btn.set_visible(
                    can_delete_wallpaper(
                        active_wp, custom_dirs=self._config.custom_workshop_dirs
                    )
                )
            else:
                self._inspector_title.set_label("Default settings")
                self._inspector_meta.set_label(f"Display {self._selected_monitor}")
                self._inspector_status_chip.set_visible(False)
                self._inspector_fav_btn.set_visible(False)
                self._inspector_multi_actions.set_visible(False)
                self._inspector_utility_bar.set_visible(False)

            cfg = self._current_settings()
            is_audio_owner = bool(self._config.audio_monitor) and (
                self._config.audio_monitor == self._selected_monitor
            )
            effective_silent = cfg.silent or not is_audio_owner
            self._mute_button.set_active(not bool(self._config.audio_monitor) or effective_silent)
            self._update_mute_button_ui()

            audio_btn = self._audio_source_buttons.get(self._config.audio_monitor)
            if audio_btn is not None:
                audio_btn.set_active(True)
            if hasattr(self, "_audio_source_icon"):
                self._audio_source_icon.set_from_icon_name(
                    "audio-volume-high-symbolic"
                    if self._config.audio_monitor
                    else "audio-volume-muted-symbolic"
                )

            self._volume_scale.set_value(0 if cfg.silent else cfg.volume)
            self._volume_value_label.set_label("Muted" if cfg.silent else f"{cfg.volume}%")

            for fps, btn in self._fps_buttons.items():
                if fps == cfg.fps:
                    btn.set_active(True)
                    break

            scale_btn = self._scaling_buttons.get(cfg.scaling)
            if scale_btn is not None:
                scale_btn.set_active(True)

            clamp_btn = self._clamp_buttons.get(cfg.clamp)
            if clamp_btn is not None:
                clamp_btn.set_active(True)

            layer_btn = self._layer_buttons.get(self._config.wayland_layer)
            if layer_btn is not None:
                layer_btn.set_active(True)

            self._disable_mouse_switch.set_active(cfg.disable_mouse)
            self._disable_parallax_switch.set_active(cfg.disable_parallax)
            self._disable_particles_switch.set_active(cfg.disable_particles)
            self._no_audio_proc_switch.set_active(cfg.no_audio_processing)

            self._fullscreen_pause_switch.set_active(not cfg.no_fullscreen_pause)
            self._automute_switch.set_active(not cfg.no_automute)
            self._autostart_switch.set_active(is_autostart_enabled())
            self._tray_switch.set_active(self._config.minimize_to_tray)
            self._ap_battery_switch.set_active(self._config.pause_on_battery)
            self._ap_power_saver_switch.set_active(self._config.pause_on_power_saver)
            self._ap_gamemode_switch.set_active(self._config.pause_on_gamemode)
            self._ap_apps_entry.set_text(", ".join(self._config.pause_apps))
            self._sync_wallpaper_properties_ui(active_wp, cfg)
        finally:
            self._syncing_settings_ui = False

    def _sync_wallpaper_properties_ui(
        self, wp: Wallpaper | None, cfg: WallpaperSettings, *, force: bool = False
    ) -> None:
        wp_id = wp.id if wp else None
        if not force and wp_id == self._rendered_props_wp_id:
            return
        self._rendered_props_wp_id = wp_id

        while (child := self._props_list_box.get_first_child()) is not None:
            self._props_list_box.remove(child)

        if wp is None:
            self._props_group.set_visible(False)
            return

        if wp.id not in self._props_cache:
            self._props_cache[wp.id] = load_wallpaper_properties(wp.path)
        props = self._props_cache[wp.id]

        if not props:
            self._props_group.set_visible(False)
            return

        self._props_group.set_visible(True)
        for prop in props[:20]:
            current_val = cfg.properties.get(prop.key, prop.default)
            self._props_list_box.append(self._build_property_widget(prop, current_val))

    def _build_property_widget(self, prop: WallpaperProperty, current_val: str) -> Gtk.Widget:
        if prop.prop_type == "bool":
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
            lbl = Gtk.Label(label=prop.label)
            lbl.add_css_class("settings-label")
            lbl.set_xalign(0)
            lbl.set_hexpand(True)
            lbl.set_ellipsize(Pango.EllipsizeMode.END)
            sw = Gtk.Switch()
            sw.set_valign(Gtk.Align.CENTER)
            sw.set_active(current_val.lower() in ("1", "true"))
            sw.connect("notify::active", self._on_prop_bool_toggled, prop.key)
            row.append(lbl)
            row.append(sw)
            return row

        if prop.prop_type == "slider":
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            lbl = Gtk.Label(label=prop.label)
            lbl.add_css_class("settings-label")
            lbl.set_xalign(0)
            lbl.set_hexpand(True)
            lbl.set_ellipsize(Pango.EllipsizeMode.END)
            try:
                num = float(current_val)
            except ValueError:
                num = prop.min_val
            val_lbl = Gtk.Label(label=f"{num:g}")
            val_lbl.add_css_class("settings-value")
            hdr.append(lbl)
            hdr.append(val_lbl)
            box.append(hdr)

            scale = Gtk.Scale.new_with_range(
                Gtk.Orientation.HORIZONTAL, prop.min_val, prop.max_val, prop.step
            )
            scale.set_draw_value(False)
            scale.set_value(max(prop.min_val, min(prop.max_val, num)))
            scale.connect("value-changed", self._on_prop_slider_changed, prop.key, val_lbl)
            box.append(scale)
            return box

        if prop.prop_type == "combo":
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            lbl = Gtk.Label(label=prop.label)
            lbl.add_css_class("settings-label")
            lbl.set_xalign(0)
            lbl.set_ellipsize(Pango.EllipsizeMode.END)
            box.append(lbl)

            labels = [opt_lbl for opt_lbl, _ in prop.options]
            values = [opt_val for _, opt_val in prop.options]
            dd = Gtk.DropDown.new_from_strings(labels)
            dd.set_hexpand(True)
            selected_idx = values.index(current_val) if current_val in values else 0
            dd.set_selected(selected_idx)
            dd.connect("notify::selected", self._on_prop_combo_changed, prop.key, values)
            box.append(dd)
            return box

        if prop.prop_type == "color":
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
            lbl = Gtk.Label(label=prop.label)
            lbl.add_css_class("settings-label")
            lbl.set_xalign(0)
            lbl.set_hexpand(True)
            lbl.set_ellipsize(Pango.EllipsizeMode.END)

            color_dialog = Gtk.ColorDialog(with_alpha=False)
            color_btn = Gtk.ColorDialogButton(dialog=color_dialog)
            rgba = Gdk.RGBA()
            parts = current_val.replace(",", " ").split()
            try:
                rgba.red = max(0.0, min(1.0, float(parts[0])))
                rgba.green = max(0.0, min(1.0, float(parts[1])))
                rgba.blue = max(0.0, min(1.0, float(parts[2])))
            except (IndexError, ValueError):
                rgba.red, rgba.green, rgba.blue = 0.0, 0.0, 0.0
            rgba.alpha = 1.0
            color_btn.set_rgba(rgba)
            color_btn.connect("notify::rgba", self._on_prop_color_changed, prop.key)
            row.append(lbl)
            row.append(color_btn)
            return row

        # text property
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        lbl = Gtk.Label(label=prop.label)
        lbl.add_css_class("settings-label")
        lbl.set_xalign(0)
        lbl.set_ellipsize(Pango.EllipsizeMode.END)
        entry = Gtk.Entry()
        entry.set_text(current_val)
        entry.connect("activate", self._on_prop_text_activated, prop.key)
        box.append(lbl)
        box.append(entry)
        return box

    def _set_wallpaper_property(self, key: str, value: str, *, debounce: bool = False) -> None:
        if self._syncing_settings_ui:
            return
        target = self._target_settings_object()
        if target.properties.get(key) == value:
            return
        target.properties[key] = value
        save_config(self._config)
        self._reset_override_btn.set_visible(
            bool(self._active_wallpaper_for(self._selected_monitor))
        )
        if debounce:
            if self._prop_debounce_id:
                GLib.source_remove(self._prop_debounce_id)
            self._prop_debounce_id = GLib.timeout_add(260, self._flush_prop_change)
        else:
            self._reapply_running_with_current_settings()

    def _flush_prop_change(self) -> bool:
        self._prop_debounce_id = 0
        self._reapply_running_with_current_settings()
        return False

    def _on_prop_bool_toggled(self, switch: Gtk.Switch, _pspec: object, key: str) -> None:
        self._set_wallpaper_property(key, "1" if switch.get_active() else "0")

    def _on_prop_slider_changed(
        self, scale: Gtk.Scale, key: str, val_lbl: Gtk.Label
    ) -> None:
        val = scale.get_value()
        formatted = f"{val:.2f}".rstrip("0").rstrip(".") if "." in f"{val:.2f}" else f"{val:g}"
        val_lbl.set_label(formatted)
        self._set_wallpaper_property(key, formatted, debounce=True)

    def _on_prop_combo_changed(
        self, dd: Gtk.DropDown, _pspec: object, key: str, values: list[str]
    ) -> None:
        idx = dd.get_selected()
        if 0 <= idx < len(values):
            self._set_wallpaper_property(key, values[idx])

    def _on_prop_color_changed(
        self, color_btn: Gtk.ColorDialogButton, _pspec: object, key: str
    ) -> None:
        rgba = color_btn.get_rgba()
        formatted = f"{rgba.red:.3f} {rgba.green:.3f} {rgba.blue:.3f}"
        self._set_wallpaper_property(key, formatted)

    def _on_prop_text_activated(self, entry: Gtk.Entry, key: str) -> None:
        self._set_wallpaper_property(key, entry.get_text())

    def _settings_map_for(self, assignments: dict[str, Wallpaper]) -> dict[str, WallpaperSettings]:
        return {
            mon: replace(self._config.effective_settings(wp.id))
            for mon, wp in assignments.items()
        }

    def _apply_async(
        self,
        assignments: dict[str, Wallpaper],
        settings: WallpaperSettings,
        toast_on_success: str | None = None,
        *,
        only_monitor: str | None = None,
    ) -> None:
        self._apply_seq += 1
        seq = self._apply_seq
        settings_copy = replace(settings)
        assignments_copy = dict(assignments)
        settings_by_mon = self._settings_map_for(assignments_copy)
        audio_mon = self._config.audio_monitor

        def worker() -> None:
            try:
                if only_monitor and only_monitor in assignments_copy:
                    allow_audio = bool(audio_mon) and audio_mon == only_monitor
                    self._engine.apply_monitor(
                        only_monitor,
                        assignments_copy[only_monitor],
                        settings_by_mon[only_monitor],
                        allow_audio=allow_audio,
                    )
                else:
                    self._engine.apply_all(
                        assignments_copy,
                        settings_copy,
                        settings_by_monitor=settings_by_mon,
                        audio_monitor=audio_mon,
                    )
            except FileNotFoundError:
                GLib.idle_add(self._on_apply_missing_binary, seq)
                return
            except Exception as exc:
                GLib.idle_add(self._on_apply_error, seq, str(exc))
                return
            GLib.idle_add(self._on_apply_done, seq, toast_on_success)

        threading.Thread(target=worker, daemon=True).start()

    def _on_apply_missing_binary(self, seq: int) -> bool:
        if seq == self._apply_seq:
            self._engine_banner.set_revealed(True)
            self._show_toast("linux-wallpaperengine not found")
        return False

    def _on_apply_error(self, seq: int, message: str) -> bool:
        if seq == self._apply_seq:
            self._show_toast(f"Failed to start wallpaper: {message}")
        return False

    def _on_apply_done(self, seq: int, toast: str | None) -> bool:
        if seq == self._apply_seq:
            self._pause_arbiter.set_reason("manual", False)
            if self._pause_arbiter.is_paused and self._engine_running:
                self._engine.pause_all()
                self._sync_active_indicators()
            if toast:
                self._show_toast(toast)
        return False

    def _reapply_running_with_current_settings(self, *, only_selected: bool = True) -> None:
        assignments = self._running_assignments()
        if not assignments:
            return
        mon = self._selected_monitor if (only_selected and self._selected_monitor in assignments) else None
        self._apply_async(assignments, self._current_settings(), only_monitor=mon)

    def _on_audio_source_toggled(self, button: Gtk.ToggleButton, monitor_key: str) -> None:
        if self._syncing_settings_ui or not button.get_active():
            return
        self._config.audio_monitor = monitor_key
        if monitor_key:
            # Ensure the chosen audio monitor's wallpaper is unmuted
            wid = self._active_wallpaper_for(monitor_key)
            if wid:
                if wid not in self._config.wallpaper_settings:
                    self._config.wallpaper_settings[wid] = replace(self._config.default_settings)
                self._config.wallpaper_settings[wid].silent = False
                if self._config.wallpaper_settings[wid].volume <= 0:
                    self._config.wallpaper_settings[wid].volume = 50
            else:
                self._config.default_settings.silent = False
        save_config(self._config)
        self._sync_settings_ui()
        self._update_display_overview()
        self._update_tray_state()

        assignments = self._running_assignments()
        if assignments:
            toast = f"Audio source: {monitor_key}" if monitor_key else "Audio muted"
            volumes = {m: self._config.effective_settings(wp.id).volume for m, wp in assignments.items()}
            silents = {m: self._config.effective_settings(wp.id).silent for m, wp in assignments.items()}
            if self._engine.set_live_audio_routing(
                self._config.audio_monitor, volumes, silent_by_monitor=silents
            ):
                self._show_toast(toast)
            else:
                self._apply_async(assignments, self._current_settings(), toast_on_success=toast)

    def _on_reset_wallpaper_settings(self, *_args: object) -> None:
        active_id = self._active_wallpaper_for(self._selected_monitor)
        if not active_id:
            return
        prev = self._config.wallpaper_settings.pop(active_id, None)
        if prev is None:
            return
        save_config(self._config)
        self._rendered_props_wp_id = None
        self._sync_settings_ui()
        self._update_display_overview()
        self._update_tray_state()
        if self._engine_running:
            defaults = self._config.default_settings
            audio_ok = True
            if prev.silent != defaults.silent or prev.volume != defaults.volume:
                assignments = self._running_assignments()
                if assignments:
                    volumes = {
                        m: self._config.effective_settings(wp.id).volume
                        for m, wp in assignments.items()
                    }
                    silents = {
                        m: self._config.effective_settings(wp.id).silent
                        for m, wp in assignments.items()
                    }
                    audio_ok = self._engine.set_live_audio_routing(
                        self._config.audio_monitor, volumes, silent_by_monitor=silents
                    )
            live_fields: set[str] = set()
            if prev.fps != defaults.fps:
                live_fields.add("fps")
            if prev.scaling != defaults.scaling:
                live_fields.add("scaling")
            if prev.no_fullscreen_pause != defaults.no_fullscreen_pause:
                live_fields.add("pause_on_fullscreen")
            if prev.no_automute != defaults.no_automute:
                live_fields.add("automute")
            live_ok = (
                self._engine.send_live_settings(
                    self._selected_monitor, defaults, fields=live_fields
                )
                if live_fields
                else True
            )
            props_changed = prev.properties != defaults.properties
            adv_changed = (
                prev.clamp != defaults.clamp
                or prev.disable_mouse != defaults.disable_mouse
                or prev.disable_parallax != defaults.disable_parallax
                or prev.disable_particles != defaults.disable_particles
                or prev.no_audio_processing != defaults.no_audio_processing
            )
            if not (audio_ok and live_ok) or props_changed or adv_changed:
                self._reapply_running_with_current_settings()
        self._show_toast("Reset to default settings")

    def _on_volume_changed(self, scale: Gtk.Scale) -> None:
        if self._syncing_settings_ui:
            return
        val = int(round(scale.get_value()))
        target = self._target_settings_object()
        switched_audio_owner = False
        if val <= 0:
            target.silent = True
            if self._config.audio_monitor == self._selected_monitor:
                self._config.audio_monitor = ""
                switched_audio_owner = True
            self._volume_value_label.set_label("Muted")
        else:
            target.silent = False
            target.volume = val
            if self._config.audio_monitor != self._selected_monitor:
                self._config.audio_monitor = self._selected_monitor
                switched_audio_owner = True
            self._volume_value_label.set_label(f"{val}%")

        self._syncing_settings_ui = True
        self._mute_button.set_active(not bool(self._config.audio_monitor) or target.silent)
        self._update_mute_button_ui()
        audio_btn = self._audio_source_buttons.get(self._config.audio_monitor)
        if audio_btn is not None:
            audio_btn.set_active(True)
        self._reset_override_btn.set_visible(
            bool(self._active_wallpaper_for(self._selected_monitor))
        )
        self._syncing_settings_ui = False

        save_config(self._config)

        if self._engine_running:
            assignments = self._running_assignments()
            if assignments:
                volumes = {
                    m: self._config.effective_settings(wp.id).volume for m, wp in assignments.items()
                }
                silents = {
                    m: self._config.effective_settings(wp.id).silent for m, wp in assignments.items()
                }
                if self._engine.set_live_audio_routing(
                    self._config.audio_monitor, volumes, silent_by_monitor=silents
                ):
                    if self._volume_debounce_id:
                        GLib.source_remove(self._volume_debounce_id)
                        self._volume_debounce_id = 0
                    return

        if self._volume_debounce_id:
            GLib.source_remove(self._volume_debounce_id)
        self._volume_debounce_id = GLib.timeout_add(
            240, self._flush_volume_change, not switched_audio_owner
        )

    def _flush_volume_change(self, only_selected: bool = True) -> bool:
        self._volume_debounce_id = 0
        self._reapply_running_with_current_settings(only_selected=only_selected)
        return False

    def _on_fps_toggled(self, button: Gtk.ToggleButton, fps: int) -> None:
        if self._syncing_settings_ui or not button.get_active():
            return
        if self._current_settings().fps == fps:
            return
        target = self._target_settings_object()
        target.fps = fps
        save_config(self._config)
        self._sync_settings_ui()
        self._update_display_overview()
        self._update_tray_state()
        if not (
            self._engine_running
            and self._engine.send_live_settings(self._selected_monitor, target, fields={"fps"})
        ):
            self._reapply_running_with_current_settings()

    def _on_scaling_toggled(self, button: Gtk.ToggleButton, mode: ScalingMode) -> None:
        if self._syncing_settings_ui or not button.get_active():
            return
        if self._current_settings().scaling == mode:
            return
        target = self._target_settings_object()
        target.scaling = mode
        save_config(self._config)
        self._sync_settings_ui()
        self._update_display_overview()
        self._update_tray_state()
        if not (
            self._engine_running
            and self._engine.send_live_settings(self._selected_monitor, target, fields={"scaling"})
        ):
            self._reapply_running_with_current_settings()

    def _on_clamp_toggled(self, button: Gtk.ToggleButton, mode: ClampMode) -> None:
        if self._syncing_settings_ui or not button.get_active():
            return
        if self._current_settings().clamp == mode:
            return
        target = self._target_settings_object()
        target.clamp = mode
        save_config(self._config)
        self._sync_settings_ui()
        self._update_display_overview()
        self._update_tray_state()
        self._reapply_running_with_current_settings()

    def _on_wayland_layer_toggled(
        self, button: Gtk.ToggleButton, layer: WaylandLayer
    ) -> None:
        if self._syncing_settings_ui or not button.get_active():
            return
        if self._config.wayland_layer == layer:
            return
        self._config.wayland_layer = layer
        self._engine.wayland_layer = layer
        save_config(self._config)
        self._reapply_running_with_current_settings(only_selected=False)

    def _on_engine_flag_toggled(
        self, switch: Gtk.Switch, _pspec: object, attr_name: str
    ) -> None:
        if self._syncing_settings_ui:
            return
        value = switch.get_active()
        if getattr(self._current_settings(), attr_name) == value:
            return
        target = self._target_settings_object()
        setattr(target, attr_name, value)
        save_config(self._config)
        self._sync_settings_ui()
        self._update_display_overview()
        self._update_tray_state()
        self._reapply_running_with_current_settings()

    def _on_sort_changed(self, dropdown: Gtk.DropDown, _pspec: object) -> None:
        idx = dropdown.get_selected()
        if 0 <= idx < len(_SORT_OPTIONS):
            mode = _SORT_OPTIONS[idx][0]
            if self._config.sort_mode != mode:
                self._config.sort_mode = mode
                save_config(self._config)
                self._flowbox.invalidate_sort()

    def _on_inspector_favorite_toggled(self, button: Gtk.ToggleButton) -> None:
        if self._syncing_settings_ui:
            return
        active_id = self._active_wallpaper_for(self._selected_monitor)
        if not active_id:
            return
        is_fav = button.get_active()
        if is_fav and active_id not in self._config.favorites:
            self._config.favorites.append(active_id)
        elif not is_fav and active_id in self._config.favorites:
            self._config.favorites.remove(active_id)
        button.set_icon_name("starred-symbolic" if is_fav else "non-starred-symbolic")
        card = self._cards_by_id.get(active_id)
        if card is not None:
            card.set_favorite(is_fav)
        save_config(self._config)
        self._update_filter_counts()
        self._flowbox.invalidate_sort()
        self._apply_filters()

    def _on_apply_to_all_clicked(self, *_args: object) -> None:
        active_id = self._active_wallpaper_for(self._selected_monitor)
        wp = self._wallpapers_by_id.get(active_id) if active_id else None
        if wp is None or not self._monitors:
            return
        assignments = {mon.name: wp for mon in self._monitors}
        settings = self._config.effective_settings(wp.id)
        self._engine_running = True
        self._config.span_mode = False
        self._config.span_wallpaper_id = ""
        self._config.active_wallpapers = {m: w.id for m, w in assignments.items()}
        save_config(self._config)
        self._sync_active_indicators()
        self._apply_async(
            assignments,
            settings,
            toast_on_success=f"Applied {wp.title} to all displays",
        )

    def _on_span_clicked(self, *_args: object) -> None:
        active_id = self._active_wallpaper_for(self._selected_monitor)
        wp = self._wallpapers_by_id.get(active_id) if active_id else None
        if wp is None or len(self._monitors) < 2:
            return
        self._apply_span_wallpaper(wp, show_toast=True)

    def _apply_span_wallpaper(
        self,
        wp: Wallpaper,
        *,
        show_toast: bool = True,
        custom_toast: str | None = None,
    ) -> None:
        if len(self._monitors) < 2:
            return
        self._apply_seq += 1
        seq = self._apply_seq
        monitors = list(self._monitors)
        settings = replace(self._config.effective_settings(wp.id))
        allow_audio = bool(self._config.audio_monitor) and not settings.silent

        self._config.span_mode = True
        self._config.span_wallpaper_id = wp.id
        self._config.active_wallpapers = {m.name: wp.id for m in monitors}
        self._engine_running = True
        save_config(self._config)
        self._sync_active_indicators()
        if show_toast:
            self._show_toast("Preparing span wallpaper…")

        def worker() -> None:
            try:
                span_assignments, cropped = prepare_span_wallpapers(wp, monitors)
                self._engine.apply_span(span_assignments, settings, allow_audio=allow_audio)
            except FileNotFoundError:
                GLib.idle_add(self._on_apply_missing_binary, seq)
                return
            except Exception as exc:
                GLib.idle_add(self._on_apply_error, seq, str(exc))
                return
            msg = custom_toast or (
                f"Spanning {wp.title} (cropped)" if cropped else f"Spanning {wp.title} (synced)"
            )
            GLib.idle_add(self._on_apply_done, seq, msg if show_toast else None)

        threading.Thread(target=worker, daemon=True).start()

    def _on_open_wallpaper_folder(self, *_args: object) -> None:
        active_id = self._active_wallpaper_for(self._selected_monitor)
        wp = self._wallpapers_by_id.get(active_id) if active_id else None
        if wp is None:
            return
        try:
            Gio.AppInfo.launch_default_for_uri(wp.path.as_uri(), None)
        except Exception as exc:
            self._show_toast(f"Could not open folder: {exc}")

    def _on_open_wallpaper_workshop(self, *_args: object) -> None:
        active_id = self._active_wallpaper_for(self._selected_monitor)
        if not active_id or not active_id.isdigit():
            return
        if not open_steam_workshop(active_id):
            self._show_toast("Could not open Steam Workshop")

    def _on_random_wallpaper(self, *_args: object) -> None:
        candidates = [wp for wp in self._wallpapers if self._matches_active_filter(wp)]
        if not candidates:
            return
        current_id = self._active_wallpaper_for(self._selected_monitor)
        if len(candidates) > 1 and current_id:
            candidates = [wp for wp in candidates if wp.id != current_id]
        chosen = random.choice(candidates)
        monitor = self._selected_monitor
        assignments = self._running_assignments()
        assignments[monitor] = chosen
        settings = self._config.effective_settings(chosen.id)
        self._engine_running = True
        self._config.span_mode = False
        self._config.span_wallpaper_id = ""
        self._config.active_wallpapers = {m: w.id for m, w in assignments.items()}
        if not self._config.audio_monitor and not settings.silent:
            self._config.audio_monitor = monitor
        save_config(self._config)
        self._sync_active_indicators()
        self._split_view.set_show_sidebar(True)
        self._apply_async(
            assignments,
            settings,
            toast_on_success=f"Applied {chosen.title} to {monitor}",
            only_monitor=monitor,
        )

    def _apply_pause_transition(self, should_pause: bool | None, *, toast: bool = False) -> None:
        if should_pause is None or not self._engine_running:
            return
        if should_pause:
            self._engine.pause_all()
            if toast:
                reason = self._pause_arbiter.summary_label()
                self._show_toast(
                    f"Paused ({reason})" if reason and reason != "Manual" else "Wallpapers paused"
                )
        else:
            self._engine.resume_all()
            if toast:
                self._show_toast("Wallpapers resumed")
        self._sync_active_indicators()

    def _on_auto_pause_reason_changed(self, reason: str, active: bool) -> None:
        transition = self._pause_arbiter.set_reason(reason, active)
        if transition is not None:
            self._apply_pause_transition(transition, toast=self._engine_running)
        elif self._engine_running and self._pause_arbiter.is_paused:
            self._sync_active_indicators()

    def _on_auto_pause_apps_changed(self, matched_apps: list[str]) -> None:
        new_reasons = {f"app:{name}" for name in matched_apps}
        was_paused = self._pause_arbiter.is_paused
        self._pause_arbiter.clear_prefix("app:")
        for reason in new_reasons:
            self._pause_arbiter.set_reason(reason, True)
        now_paused = self._pause_arbiter.is_paused
        if was_paused != now_paused:
            self._apply_pause_transition(now_paused, toast=self._engine_running)
        elif self._engine_running and now_paused:
            self._sync_active_indicators()

    def _on_auto_pause_switch_toggled(
        self, switch: Gtk.Switch, _pspec: object, attr_name: str
    ) -> None:
        if self._syncing_settings_ui:
            return
        setattr(self._config, attr_name, switch.get_active())
        save_config(self._config)
        self._auto_pause.configure(
            on_battery=self._config.pause_on_battery,
            on_power_saver=self._config.pause_on_power_saver,
            on_gamemode=self._config.pause_on_gamemode,
            pause_apps=self._config.pause_apps,
        )

    def _on_auto_pause_apps_saved(self, *_args: object) -> None:
        if self._syncing_settings_ui:
            return
        apps = parse_pause_apps_text(self._ap_apps_entry.get_text())
        self._config.pause_apps = apps
        save_config(self._config)
        self._auto_pause.configure(
            on_battery=self._config.pause_on_battery,
            on_power_saver=self._config.pause_on_power_saver,
            on_gamemode=self._config.pause_on_gamemode,
            pause_apps=self._config.pause_apps,
        )
        self._show_toast(
            f"Watching {len(apps)} app rule(s)" if apps else "App pause rules cleared"
        )

    def _on_pause_toggled(self, button: Gtk.ToggleButton) -> None:
        if self._syncing_settings_ui:
            return
        if not self._engine_running:
            self._syncing_settings_ui = True
            button.set_active(False)
            self._syncing_settings_ui = False
            return
        if button.get_active():
            self._pause_arbiter.set_reason("manual", True)
            self._engine.pause_all()
            self._show_toast("Wallpapers paused")
        else:
            self._pause_arbiter.set_reason("manual", False)
            if self._pause_arbiter.is_paused:
                # Clear auto-pause reasons only when user explicitly clicks resume? Better:
                # keep auto-pause active and explain why it stays paused.
                reason = self._pause_arbiter.summary_label()
                self._show_toast(f"Still paused by {reason}")
            else:
                self._engine.resume_all()
                self._show_toast("Wallpapers resumed")
        self._sync_active_indicators()

    def _on_fullscreen_pause_toggled(self, switch: Gtk.Switch, _pspec: object) -> None:
        if self._syncing_settings_ui:
            return
        no_fullscreen_pause = not switch.get_active()
        if self._current_settings().no_fullscreen_pause == no_fullscreen_pause:
            return
        target = self._target_settings_object()
        target.no_fullscreen_pause = no_fullscreen_pause
        save_config(self._config)
        self._sync_settings_ui()
        self._update_display_overview()
        self._update_tray_state()
        if not (
            self._engine_running
            and self._engine.send_live_settings(
                self._selected_monitor, target, fields={"pause_on_fullscreen"}
            )
        ):
            self._reapply_running_with_current_settings()

    def _on_automute_toggled(self, switch: Gtk.Switch, _pspec: object) -> None:
        if self._syncing_settings_ui:
            return
        no_automute = not switch.get_active()
        if self._current_settings().no_automute == no_automute:
            return
        target = self._target_settings_object()
        target.no_automute = no_automute
        save_config(self._config)
        self._sync_settings_ui()
        self._update_display_overview()
        self._update_tray_state()
        if not (
            self._engine_running
            and self._engine.send_live_settings(
                self._selected_monitor, target, fields={"automute"}
            )
        ):
            self._reapply_running_with_current_settings()

    def _on_autostart_toggled(self, switch: Gtk.Switch, _pspec: object) -> None:
        if self._syncing_settings_ui:
            return
        enabled = set_autostart(switch.get_active())
        self._config.autostart_enabled = enabled
        save_config(self._config)
        self._show_toast("Autostart enabled" if enabled else "Autostart disabled")

    def _on_tray_switch_toggled(self, switch: Gtk.Switch, _pspec: object) -> None:
        if self._syncing_settings_ui:
            return
        self._config.minimize_to_tray = switch.get_active()
        save_config(self._config)
        self._show_toast(
            "Will keep running in tray"
            if self._config.minimize_to_tray
            else "Closing window will quit"
        )

    def _cancel_all_playlist_timers(self) -> None:
        for timer_id in self._playlist_timers.values():
            GLib.source_remove(timer_id)
        self._playlist_timers.clear()
        self._playlist_timer_specs.clear()

    def _sync_playlist_timers(self) -> None:
        desired: dict[str, tuple[str, int]] = {}
        for mon, pl_name in list(self._config.active_playlists.items()):
            pl = get_playlist(self._config, pl_name)
            if pl is None:
                del self._config.active_playlists[mon]
                continue
            desired[mon] = (pl.name, max(60, int(pl.interval_minutes) * 60))

        for mon in list(self._playlist_timers.keys()):
            if mon not in desired or self._playlist_timer_specs.get(mon) != desired[mon]:
                GLib.source_remove(self._playlist_timers.pop(mon))
                self._playlist_timer_specs.pop(mon, None)

        for mon, spec in desired.items():
            if mon not in self._playlist_timers:
                _name, seconds = spec
                self._playlist_timer_specs[mon] = spec
                self._playlist_timers[mon] = GLib.timeout_add_seconds(
                    seconds, self._on_playlist_tick, mon
                )

    def _on_playlist_tick(self, monitor: str) -> bool:
        if not self._engine.is_paused():
            self._advance_playlist(monitor, show_toast=False)
        return True

    def _advance_playlist(self, monitor: str, *, show_toast: bool = False) -> bool:
        pl_name = self._config.active_playlists.get(monitor)
        if not pl_name:
            return False
        pl = get_playlist(self._config, pl_name)
        if pl is None:
            return False
        available = set(self._wallpapers_by_id.keys())
        current_id = self._active_wallpaper_for(monitor)
        next_id = pick_next_wallpaper(pl, current_id, available)
        if next_id is None:
            return False
        wp = self._wallpapers_by_id.get(next_id)
        if wp is None:
            return False

        assignments = self._running_assignments()
        assignments[monitor] = wp
        settings = self._config.effective_settings(wp.id)
        self._engine_running = True
        self._config.span_mode = False
        self._config.span_wallpaper_id = ""
        self._config.active_wallpapers = {m: w.id for m, w in assignments.items()}
        if not self._config.audio_monitor and not settings.silent:
            self._config.audio_monitor = monitor
        save_config(self._config)
        self._sync_active_indicators()
        self._apply_async(
            assignments,
            settings,
            toast_on_success=(f"{pl.name}: {wp.title}" if show_toast else None),
            only_monitor=monitor,
        )
        return True

    def _on_next_playlist_clicked(self, *_args: object) -> None:
        if not self._advance_playlist(self._selected_monitor, show_toast=True):
            self._show_toast("No wallpapers available in this playlist")

    def _on_open_playlists_dialog(self, *_args: object) -> None:
        dialog = PlaylistsDialog(
            self,
            self._config,
            self._wallpapers,
            self._selected_monitor,
            on_changed=self._on_playlists_changed,
            on_advance=lambda mon: self._advance_playlist(mon, show_toast=True),
        )
        dialog.present()

    def _on_playlists_changed(self) -> None:
        save_config(self._config)
        self._sync_playlist_timers()
        self._sync_active_indicators()

    def _populate_inspector_playlist_popover(self, *_args: object) -> None:
        while (child := self._inspector_playlist_popover_box.get_first_child()) is not None:
            self._inspector_playlist_popover_box.remove(child)
        active_id = self._active_wallpaper_for(self._selected_monitor)
        if not active_id or not self._config.playlists:
            lbl = Gtk.Label(label="No playlists")
            lbl.add_css_class("settings-hint")
            self._inspector_playlist_popover_box.append(lbl)
            return
        for pl in self._config.playlists:
            cb = Gtk.CheckButton(label=pl.name)
            cb.set_active(active_id in pl.wallpaper_ids)
            cb.connect("toggled", self._on_inspector_playlist_check_toggled, pl.name, active_id)
            self._inspector_playlist_popover_box.append(cb)

    def _on_inspector_playlist_check_toggled(
        self, cb: Gtk.CheckButton, pl_name: str, wp_id: str
    ) -> None:
        pl = get_playlist(self._config, pl_name)
        if pl is None:
            return
        if cb.get_active() != (wp_id in pl.wallpaper_ids):
            toggle_wallpaper_in_playlist(pl, wp_id)
            save_config(self._config)

    def _on_open_profiles_dialog(self, *_args: object) -> None:
        dialog = ProfilesDialog(
            self,
            self._config,
            on_changed=lambda: save_config(self._config),
            on_apply=lambda name: self._apply_profile_by_name(name, show_toast=False),
        )
        dialog.present()

    def _apply_profile_by_name(self, name: str, *, show_toast: bool = True) -> tuple[bool, str]:
        prof = get_profile(self._config, name)
        if prof is None:
            return False, f"Profile '{name}' not found"

        connected = [m.name for m in self._monitors]
        available_playlists = {pl.name for pl in self._config.playlists}
        assignments, audio_mon, resolved_playlists, warnings = resolve_profile_assignments(
            prof, connected, self._wallpapers_by_id, available_playlists
        )
        if not assignments:
            msg = f"Profile '{name}' has no available wallpapers"
            if warnings:
                msg += f" ({warnings[0]})"
            if show_toast:
                self._show_toast(msg)
            return False, msg

        self._config.active_profile = prof.name
        self._config.active_wallpapers = {m: w.id for m, w in assignments.items()}
        self._config.audio_monitor = audio_mon
        self._config.active_playlists = resolved_playlists
        self._config.span_mode = prof.span_mode
        self._config.span_wallpaper_id = prof.span_wallpaper_id
        self._engine_running = True
        save_config(self._config)
        self._sync_playlist_timers()
        self._sync_active_indicators()

        msg = f"Applied profile {prof.name}"
        if warnings:
            msg += f" ({len(warnings)} skipped)"
        if prof.span_mode and prof.span_wallpaper_id and prof.span_wallpaper_id in self._wallpapers_by_id:
            self._apply_span_wallpaper(
                self._wallpapers_by_id[prof.span_wallpaper_id],
                show_toast=show_toast,
                custom_toast=msg,
            )
            return True, msg
        self._apply_async(
            assignments,
            self._current_settings(),
            toast_on_success=(msg if show_toast else None),
        )
        return True, msg

    def _on_open_setup_assistant(self, *_args: object) -> None:
        dialog = SetupAssistantDialog(self, self._config, self._on_setup_saved)
        dialog.present()

    def _missing_backend_banner_title(self) -> str:
        if getattr(self._engine, "backend_name", "cli") == "kde-plugin":
            return "KDE Plasma Wallpaper Engine plugin not found — open Setup assistant to install or switch backend"
        return "linux-wallpaperengine not found in PATH — install it to apply wallpapers"

    def _on_setup_saved(self) -> None:
        save_config(self._config)
        self._engine = create_engine_controller(
            self._config.binary_path,
            backend=self._config.backend,
            wayland_layer=self._config.wayland_layer,
        )
        self._engine_banner.set_title(self._missing_backend_banner_title())
        self._engine_banner.set_revealed(self._engine.binary is None)
        self._refresh_wallpapers(show_toast=True)

    def _on_overview_select_monitor(self, monitor_name: str) -> None:
        btn = self._monitor_buttons.get(monitor_name)
        if btn is not None and not btn.get_active():
            btn.set_active(True)
            return
        self._selected_monitor = monitor_name
        self._workshop_view.set_target_monitor(monitor_name)
        self._sync_active_indicators()

    def _on_monitor_toggled(self, button: Gtk.ToggleButton, monitor_name: str) -> None:
        if not button.get_active():
            return
        self._selected_monitor = monitor_name
        self._workshop_view.set_target_monitor(monitor_name)
        self._sync_active_indicators()

    def _on_filter_toggled(self, button: Gtk.ToggleButton, key: str) -> None:
        if not button.get_active():
            return
        self._active_filter = key
        self._apply_filters()

    def _on_search_changed(self, entry: Gtk.SearchEntry) -> None:
        self._search_query = entry.get_text()
        self._apply_filters()

    def _on_reset_filters(self, *_args: object) -> None:
        self._search_entry.set_text("")
        self._search_query = ""
        self._filter_buttons["all"].set_active(True)
        self._active_filter = "all"
        self._apply_filters()

    def _on_mute_toggled(self, button: Gtk.ToggleButton) -> None:
        if self._syncing_settings_ui:
            return
        muted = button.get_active()
        if muted:
            self._config.audio_monitor = ""
        else:
            self._config.audio_monitor = self._selected_monitor
            target = self._target_settings_object()
            target.silent = False
            if target.volume <= 0:
                target.volume = 50
        save_config(self._config)
        self._sync_settings_ui()
        self._update_display_overview()
        self._update_tray_state()

        assignments = self._running_assignments()
        if assignments:
            volumes = {m: self._config.effective_settings(wp.id).volume for m, wp in assignments.items()}
            silents = {m: self._config.effective_settings(wp.id).silent for m, wp in assignments.items()}
            if not self._engine.set_live_audio_routing(
                self._config.audio_monitor, volumes, silent_by_monitor=silents
            ):
                self._apply_async(assignments, self._current_settings())

    def _update_mute_button_ui(self) -> None:
        if self._mute_button.get_active():
            self._mute_button.set_icon_name("audio-volume-muted-symbolic")
            self._mute_button.set_tooltip_text("Audio muted")
        else:
            self._mute_button.set_icon_name("audio-volume-high-symbolic")
            self._mute_button.set_tooltip_text("Audio enabled")

    def _on_wallpaper_activated(self, _flowbox: Gtk.FlowBox, child: Gtk.FlowBoxChild) -> None:
        card = child.get_child()
        if not isinstance(card, WallpaperCard):
            return

        wp = card.wallpaper
        monitor = self._selected_monitor

        assignments = self._running_assignments()
        assignments[monitor] = wp
        settings = self._config.effective_settings(wp.id)

        self._engine_running = True
        self._config.span_mode = False
        self._config.span_wallpaper_id = ""
        self._config.active_wallpapers = {m: w.id for m, w in assignments.items()}
        # If no audio monitor is chosen yet and this wallpaper has audio enabled, assign it here
        if not self._config.audio_monitor and not settings.silent:
            self._config.audio_monitor = monitor
        save_config(self._config)
        self._sync_active_indicators()
        self._split_view.set_show_sidebar(True)

        self._apply_async(
            assignments,
            settings,
            toast_on_success=f"Applied {wp.title} to {monitor}",
            only_monitor=monitor,
        )

    def _on_stop_clicked(self, *_args: object) -> None:
        monitor = self._selected_monitor
        assignments = self._running_assignments()

        if monitor in assignments:
            assignments.pop(monitor)
        else:
            assignments.clear()

        if self._config.active_playlists.pop(monitor, None) is not None:
            self._sync_playlist_timers()

        if assignments:
            self._engine.stop_monitor(monitor)
            if self._config.audio_monitor == monitor:
                self._config.audio_monitor = ""
            self._engine_running = True
            self._config.active_wallpapers = {m: w.id for m, w in assignments.items()}
            save_config(self._config)
            self._sync_active_indicators()
            self._show_toast(f"Stopped {monitor}")
            return

        self._engine.stop()
        self._pause_arbiter.clear_all()
        self._engine_running = False
        self._config.active_wallpapers.clear()
        self._config.active_playlists.clear()
        self._config.span_mode = False
        self._config.span_wallpaper_id = ""
        self._sync_playlist_timers()
        save_config(self._config)
        self._sync_active_indicators()
        self._show_toast("Wallpaper stopped")

    def _on_stop_all_clicked(self, *_args: object) -> None:
        self._engine.stop()
        self._pause_arbiter.clear_all()
        self._engine_running = False
        self._config.active_wallpapers.clear()
        self._config.active_playlists.clear()
        self._config.span_mode = False
        self._config.span_wallpaper_id = ""
        self._sync_playlist_timers()
        save_config(self._config)
        self._sync_active_indicators()
        self._show_toast("Stopped all displays")

    def _remote_next(self, monitor: str) -> tuple[bool, str]:
        target = monitor or (
            self._selected_monitor
            if self._selected_monitor in self._config.active_playlists
            else next(iter(self._config.active_playlists.keys()), self._selected_monitor)
        )
        if self._advance_playlist(target, show_toast=True):
            return True, f"Advanced playlist on {target}"
        return False, "No active playlist or wallpapers available"

    def _remote_random(self, monitor: str) -> tuple[bool, str]:
        target = monitor or self._selected_monitor
        candidates = [wp for wp in self._wallpapers if self._matches_active_filter(wp)] or list(
            self._wallpapers
        )
        if not candidates:
            return False, "No wallpapers found"
        cur = self._active_wallpaper_for(target)
        if len(candidates) > 1 and cur:
            candidates = [wp for wp in candidates if wp.id != cur]
        wp = random.choice(candidates)
        return self._remote_apply_wallpaper(wp.id, target)

    def _remote_pause(self) -> tuple[bool, str]:
        if not self._engine_running:
            return False, "No running wallpaper"
        self._pause_arbiter.set_reason("manual", True)
        self._engine.pause_all()
        self._sync_active_indicators()
        return True, "Paused"

    def _remote_resume(self) -> tuple[bool, str]:
        if not self._engine_running:
            return False, "No running wallpaper"
        self._pause_arbiter.set_reason("manual", False)
        if self._pause_arbiter.is_paused:
            return True, f"Still paused by {self._pause_arbiter.summary_label()}"
        self._engine.resume_all()
        self._sync_active_indicators()
        return True, "Resumed"

    def _remote_toggle_pause(self) -> tuple[bool, str]:
        if self._engine.is_paused():
            return self._remote_resume()
        return self._remote_pause()

    def _remote_mute(self) -> tuple[bool, str]:
        self._mute_button.set_active(True)
        return True, "Muted"

    def _remote_unmute(self) -> tuple[bool, str]:
        self._mute_button.set_active(False)
        return True, f"Unmuted {self._config.audio_monitor or self._selected_monitor}"

    def _remote_toggle_mute(self) -> tuple[bool, str]:
        self._on_shortcut_mute()
        return True, "Muted" if not self._config.audio_monitor else f"Unmuted {self._config.audio_monitor}"

    def _remote_stop(self, monitor: str) -> tuple[bool, str]:
        if monitor and monitor in self._config.active_wallpapers:
            prev = self._selected_monitor
            self._selected_monitor = monitor
            self._on_stop_clicked()
            self._selected_monitor = prev
            self._sync_active_indicators()
            return True, f"Stopped {monitor}"
        self._on_stop_all_clicked()
        return True, "Stopped all displays"

    def _remote_apply_wallpaper(self, wallpaper_id: str, monitor: str) -> tuple[bool, str]:
        wp = self._wallpapers_by_id.get(wallpaper_id)
        if wp is None:
            return False, f"Wallpaper '{wallpaper_id}' not found"
        target = monitor or self._selected_monitor
        assignments = self._running_assignments()
        assignments[target] = wp
        settings = self._config.effective_settings(wp.id)
        self._engine_running = True
        self._config.span_mode = False
        self._config.span_wallpaper_id = ""
        self._config.active_wallpapers = {m: w.id for m, w in assignments.items()}
        if not self._config.audio_monitor and not settings.silent:
            self._config.audio_monitor = target
        save_config(self._config)
        self._sync_active_indicators()
        self._apply_async(
            assignments,
            settings,
            toast_on_success=f"Applied {wp.title} to {target}",
            only_monitor=target,
        )
        return True, f"Applied {wp.title} to {target}"

    def _remote_apply_profile(self, profile_name: str) -> tuple[bool, str]:
        return self._apply_profile_by_name(profile_name, show_toast=True)

    def _remote_get_status(self) -> str:
        return json.dumps(
            {
                "running": self._engine_running,
                "paused": self._engine.is_paused(),
                "pause_reason": self._pause_arbiter.summary_label(),
                "active_wallpapers": dict(self._config.active_wallpapers),
                "audio_monitor": self._config.audio_monitor,
                "active_playlists": dict(self._config.active_playlists),
                "active_profile": self._config.active_profile,
                "span_mode": self._config.span_mode,
                "span_wallpaper_id": self._config.span_wallpaper_id,
            }
        )

    def _remote_show_window(self) -> tuple[bool, str]:
        self.present()
        self._update_tray_state()
        return True, "Window shown"

    def _remote_quit(self) -> tuple[bool, str]:
        GLib.idle_add(self._on_quit_app)
        return True, "Quitting"

    def _show_toast(self, message: str) -> None:
        toast = Adw.Toast.new(message)
        toast.set_use_markup(False)
        toast.set_timeout(2)
        self._toast_overlay.add_toast(toast)

    def _update_display_overview(self) -> None:
        self._display_overview.update(
            self._monitors,
            self._config.active_wallpapers,
            self._wallpapers_by_id,
            selected_monitor=self._selected_monitor,
            audio_monitor=self._config.audio_monitor,
            span_mode=self._config.span_mode,
            engine_running=self._engine_running,
        )
