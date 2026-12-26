"""Playlists and timed wallpaper rotation management dialog."""

from __future__ import annotations

from collections.abc import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gtk, Pango  # noqa: E402

from ..models import AppConfig, Playlist, PlaylistOrder, Wallpaper  # noqa: E402
from ..playlists import (  # noqa: E402
    delete_playlist,
    get_playlist,
    toggle_wallpaper_in_playlist,
    upsert_playlist,
)


class PlaylistsDialog(Adw.Window):
    """Create, edit, and start/stop rotating wallpaper playlists per monitor."""

    def __init__(
        self,
        parent: Gtk.Window,
        config: AppConfig,
        wallpapers: list[Wallpaper],
        target_monitor: str,
        *,
        on_changed: Callable[[], None],
        on_advance: Callable[[str], bool],
    ) -> None:
        super().__init__(transient_for=parent, modal=True)
        self.set_title("Playlists & rotation")
        self.set_default_size(640, 580)
        self.set_size_request(480, 440)

        self._config = config
        self._wallpapers = wallpapers
        self._target_monitor = target_monitor
        self._on_changed = on_changed
        self._on_advance = on_advance
        self._selected_name: str | None = (
            config.playlists[0].name if config.playlists else None
        )
        self._syncing = False
        self._search_query = ""
        self._check_widgets: dict[str, Gtk.CheckButton] = {}

        self._build_ui()
        self._refresh_playlist_selector()
        self._sync_editor()

    def _build_ui(self) -> None:
        self._toast_overlay = Adw.ToastOverlay()
        self.set_content(self._toast_overlay)

        toolbar_view = Adw.ToolbarView()
        self._toast_overlay.set_child(toolbar_view)

        header = Adw.HeaderBar()
        header.set_title_widget(
            Adw.WindowTitle(
                title="Playlists & rotation",
                subtitle=f"Target display: {self._target_monitor}",
            )
        )
        toolbar_view.add_top_bar(header)

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        content.set_margin_top(12)
        content.set_margin_bottom(16)
        content.set_margin_start(16)
        content.set_margin_end(16)

        # Top selector row: dropdown + New + Delete
        selector_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self._playlist_dropdown = Gtk.DropDown.new_from_strings(["No playlists"])
        self._playlist_dropdown.set_hexpand(True)
        self._playlist_dropdown.connect("notify::selected", self._on_playlist_selected)
        selector_row.append(self._playlist_dropdown)

        new_btn = Gtk.Button(label="New")
        new_btn.add_css_class("action-btn")
        new_btn.connect("clicked", self._on_new_playlist)
        selector_row.append(new_btn)

        self._delete_btn = Gtk.Button(icon_name="user-trash-symbolic")
        self._delete_btn.add_css_class("flat")
        self._delete_btn.set_tooltip_text("Delete selected playlist")
        self._delete_btn.connect("clicked", self._on_delete_playlist)
        selector_row.append(self._delete_btn)
        content.append(selector_row)

        # Editor container
        self._editor_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self._editor_box.set_vexpand(True)

        settings_group = Adw.PreferencesGroup()

        self._name_row = Adw.EntryRow(title="Playlist name")
        self._name_row.set_show_apply_button(True)
        self._name_row.connect("apply", self._on_rename_applied)
        settings_group.add(self._name_row)

        interval_row = Adw.ActionRow(title="Rotate every (minutes)")
        self._interval_spin = Gtk.SpinButton.new_with_range(1, 1440, 5)
        self._interval_spin.set_valign(Gtk.Align.CENTER)
        self._interval_spin.connect("value-changed", self._on_interval_changed)
        interval_row.add_suffix(self._interval_spin)
        settings_group.add(interval_row)

        order_row = Adw.ActionRow(title="Playback order")
        order_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        order_box.add_css_class("segmented-control")
        order_box.set_valign(Gtk.Align.CENTER)

        self._order_buttons: dict[PlaylistOrder, Gtk.ToggleButton] = {}
        first_ord: Gtk.ToggleButton | None = None
        for key, label in (("sequential", "Sequential"), ("random", "Random")):
            btn = Gtk.ToggleButton(label=label)
            btn.add_css_class("segmented-btn")
            if first_ord is None:
                first_ord = btn
            else:
                btn.set_group(first_ord)
            btn.connect("toggled", self._on_order_toggled, key)
            self._order_buttons[key] = btn  # type: ignore[index]
            order_box.append(btn)
        order_row.add_suffix(order_box)
        settings_group.add(order_row)

        self._editor_box.append(settings_group)

        # Playback actions row
        action_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self._toggle_active_btn = Gtk.Button(label=f"Start on {self._target_monitor}")
        self._toggle_active_btn.add_css_class("suggested-action")
        self._toggle_active_btn.add_css_class("action-btn")
        self._toggle_active_btn.connect("clicked", self._on_toggle_active)
        action_row.append(self._toggle_active_btn)

        self._next_now_btn = Gtk.Button(label="Next now")
        self._next_now_btn.add_css_class("action-btn")
        self._next_now_btn.connect("clicked", self._on_next_now)
        action_row.append(self._next_now_btn)

        add_favs_btn = Gtk.Button(label="Add favorites")
        add_favs_btn.add_css_class("flat")
        add_favs_btn.add_css_class("action-btn")
        add_favs_btn.set_hexpand(True)
        add_favs_btn.set_halign(Gtk.Align.END)
        add_favs_btn.connect("clicked", self._on_add_favorites)
        action_row.append(add_favs_btn)
        self._editor_box.append(action_row)

        # Wallpaper checklist header + search
        list_hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self._count_label = Gtk.Label(label="0 selected")
        self._count_label.add_css_class("settings-value")
        self._count_label.set_xalign(0)
        self._count_label.set_hexpand(True)
        list_hdr.append(self._count_label)

        search_entry = Gtk.SearchEntry()
        search_entry.set_placeholder_text("Filter wallpapers")
        search_entry.connect("search-changed", self._on_search_changed)
        list_hdr.append(search_entry)
        self._editor_box.append(list_hdr)

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scrolled.set_vexpand(True)
        scrolled.add_css_class("inspector-group")

        self._listbox = Gtk.ListBox()
        self._listbox.set_selection_mode(Gtk.SelectionMode.NONE)
        self._listbox.set_filter_func(self._filter_row)
        scrolled.set_child(self._listbox)
        self._editor_box.append(scrolled)

        self._populate_wallpaper_rows()
        content.append(self._editor_box)

        # Empty state when no playlists exist yet
        self._empty_box = Adw.StatusPage()
        self._empty_box.set_vexpand(True)
        self._empty_box.set_icon_name("view-list-symbolic")
        self._empty_box.set_title("No playlists yet")
        self._empty_box.set_description("Create a playlist to rotate wallpapers automatically.")
        empty_new_btn = Gtk.Button(label="Create playlist")
        empty_new_btn.add_css_class("suggested-action")
        empty_new_btn.set_halign(Gtk.Align.CENTER)
        empty_new_btn.connect("clicked", self._on_new_playlist)
        self._empty_box.set_child(empty_new_btn)
        content.append(self._empty_box)

        toolbar_view.set_content(content)

    def _populate_wallpaper_rows(self) -> None:
        self._check_widgets.clear()
        for wp in self._wallpapers:
            row = Gtk.ListBoxRow()
            row.wp_title = wp.title  # type: ignore[attr-defined]
            row.wp_id = wp.id  # type: ignore[attr-defined]

            box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            box.set_margin_top(6)
            box.set_margin_bottom(6)
            box.set_margin_start(6)
            box.set_margin_end(6)

            cb = Gtk.CheckButton()
            cb.connect("toggled", self._on_wp_check_toggled, wp.id)
            self._check_widgets[wp.id] = cb
            box.append(cb)

            title_lbl = Gtk.Label(label=wp.title)
            title_lbl.set_xalign(0)
            title_lbl.set_hexpand(True)
            title_lbl.set_ellipsize(Pango.EllipsizeMode.END)
            box.append(title_lbl)

            type_lbl = Gtk.Label(label=wp.display_type)
            type_lbl.add_css_class("settings-hint")
            box.append(type_lbl)

            row.set_child(box)
            self._listbox.append(row)

    def _filter_row(self, row: Gtk.ListBoxRow) -> bool:
        q = self._search_query.strip().lower()
        if not q:
            return True
        title = getattr(row, "wp_title", "").lower()
        wid = getattr(row, "wp_id", "").lower()
        return q in title or q in wid

    def _current_playlist(self) -> Playlist | None:
        if not self._selected_name:
            return None
        return get_playlist(self._config, self._selected_name)

    def _refresh_playlist_selector(self) -> None:
        self._syncing = True
        try:
            names = [pl.name for pl in self._config.playlists]
            if names:
                model = Gtk.StringList.new(names)
                self._playlist_dropdown.set_model(model)
                self._playlist_dropdown.set_sensitive(True)
                self._delete_btn.set_sensitive(True)
                if self._selected_name not in names:
                    self._selected_name = names[0]
                self._playlist_dropdown.set_selected(names.index(self._selected_name))
            else:
                self._selected_name = None
                self._playlist_dropdown.set_model(Gtk.StringList.new(["No playlists"]))
                self._playlist_dropdown.set_selected(0)
                self._playlist_dropdown.set_sensitive(False)
                self._delete_btn.set_sensitive(False)
        finally:
            self._syncing = False

    def _sync_editor(self) -> None:
        pl = self._current_playlist()
        has_pl = pl is not None
        self._editor_box.set_visible(has_pl)
        self._empty_box.set_visible(not has_pl)
        if pl is None:
            return

        self._syncing = True
        try:
            self._name_row.set_text(pl.name)
            self._interval_spin.set_value(pl.interval_minutes)
            self._order_buttons[pl.order].set_active(True)
            wp_set = set(pl.wallpaper_ids)
            for wid, cb in self._check_widgets.items():
                cb.set_active(wid in wp_set)
            self._update_count_and_active_button(pl)
        finally:
            self._syncing = False

    def _update_count_and_active_button(self, pl: Playlist) -> None:
        available = {wp.id for wp in self._wallpapers}
        valid_count = sum(1 for wid in set(pl.wallpaper_ids) if wid in available)
        self._count_label.set_label(f"{valid_count} selected")
        is_running_here = self._config.active_playlists.get(self._target_monitor) == pl.name
        if is_running_here:
            self._toggle_active_btn.set_label(f"Stop on {self._target_monitor}")
            self._toggle_active_btn.remove_css_class("suggested-action")
            self._toggle_active_btn.add_css_class("destructive-action")
        else:
            self._toggle_active_btn.set_label(f"Start on {self._target_monitor}")
            self._toggle_active_btn.remove_css_class("destructive-action")
            self._toggle_active_btn.add_css_class("suggested-action")
        self._toggle_active_btn.set_sensitive(valid_count > 0 or is_running_here)
        self._next_now_btn.set_sensitive(valid_count > 0)

    def _generate_unique_name(self) -> str:
        existing = {pl.name for pl in self._config.playlists}
        idx = 1
        while f"Playlist {idx}" in existing:
            idx += 1
        return f"Playlist {idx}"

    def _on_playlist_selected(self, dropdown: Gtk.DropDown, _pspec: object) -> None:
        if self._syncing:
            return
        idx = dropdown.get_selected()
        if 0 <= idx < len(self._config.playlists):
            self._selected_name = self._config.playlists[idx].name
            self._sync_editor()

    def _on_new_playlist(self, *_args: object) -> None:
        name = self._generate_unique_name()
        upsert_playlist(self._config, Playlist(name=name))
        self._selected_name = name
        self._refresh_playlist_selector()
        self._sync_editor()
        self._on_changed()

    def _on_delete_playlist(self, *_args: object) -> None:
        if not self._selected_name:
            return
        name = self._selected_name
        delete_playlist(self._config, name)
        self._selected_name = self._config.playlists[0].name if self._config.playlists else None
        self._refresh_playlist_selector()
        self._sync_editor()
        self._on_changed()
        self._show_toast(f"Deleted {name}")

    def _on_rename_applied(self, *_args: object) -> None:
        pl = self._current_playlist()
        if pl is None:
            return
        new_name = self._name_row.get_text().strip()
        if not new_name or new_name == pl.name:
            return
        if get_playlist(self._config, new_name) is not None:
            self._show_toast("A playlist with that name already exists")
            self._name_row.set_text(pl.name)
            return
        old_name = pl.name
        updated = Playlist(
            name=new_name,
            wallpaper_ids=list(pl.wallpaper_ids),
            interval_minutes=pl.interval_minutes,
            order=pl.order,
        )
        upsert_playlist(self._config, updated, previous_name=old_name)
        self._selected_name = new_name
        self._refresh_playlist_selector()
        self._on_changed()
        self._show_toast(f"Renamed to {new_name}")

    def _on_interval_changed(self, spin: Gtk.SpinButton) -> None:
        if self._syncing:
            return
        pl = self._current_playlist()
        if pl is None:
            return
        pl.interval_minutes = max(1, int(round(spin.get_value())))
        self._on_changed()

    def _on_order_toggled(self, button: Gtk.ToggleButton, order: PlaylistOrder) -> None:
        if self._syncing or not button.get_active():
            return
        pl = self._current_playlist()
        if pl is None or pl.order == order:
            return
        pl.order = order
        self._on_changed()

    def _on_wp_check_toggled(self, cb: Gtk.CheckButton, wp_id: str) -> None:
        if self._syncing:
            return
        pl = self._current_playlist()
        if pl is None:
            return
        in_pl = wp_id in pl.wallpaper_ids
        if cb.get_active() != in_pl:
            toggle_wallpaper_in_playlist(pl, wp_id)
            self._update_count_and_active_button(pl)
            self._on_changed()

    def _on_add_favorites(self, *_args: object) -> None:
        pl = self._current_playlist()
        if pl is None:
            return
        available = {wp.id for wp in self._wallpapers}
        added = 0
        for wid in self._config.favorites:
            if wid in available and wid not in pl.wallpaper_ids:
                pl.wallpaper_ids.append(wid)
                added += 1
        self._sync_editor()
        if added:
            self._on_changed()
            self._show_toast(f"Added {added} favorite(s)")
        else:
            self._show_toast("No new favorites to add")

    def _on_toggle_active(self, *_args: object) -> None:
        pl = self._current_playlist()
        if pl is None:
            return
        if self._config.active_playlists.get(self._target_monitor) == pl.name:
            del self._config.active_playlists[self._target_monitor]
            self._update_count_and_active_button(pl)
            self._on_changed()
            self._show_toast(f"Stopped playlist on {self._target_monitor}")
            return

        self._config.active_playlists[self._target_monitor] = pl.name
        self._update_count_and_active_button(pl)
        self._on_changed()
        self._on_advance(self._target_monitor)
        self._show_toast(f"Started {pl.name} on {self._target_monitor}")

    def _on_next_now(self, *_args: object) -> None:
        pl = self._current_playlist()
        if pl is None:
            return
        self._config.active_playlists[self._target_monitor] = pl.name
        self._update_count_and_active_button(pl)
        self._on_changed()
        if not self._on_advance(self._target_monitor):
            self._show_toast("No wallpapers available in this playlist")

    def _on_search_changed(self, entry: Gtk.SearchEntry) -> None:
        self._search_query = entry.get_text()
        self._listbox.invalidate_filter()

    def _show_toast(self, message: str) -> None:
        toast = Adw.Toast.new(message)
        toast.set_use_markup(False)
        toast.set_timeout(2)
        self._toast_overlay.add_toast(toast)
