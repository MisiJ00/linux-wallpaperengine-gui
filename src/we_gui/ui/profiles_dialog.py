"""Modal dialog for managing and applying multi-monitor profiles / presets."""

from __future__ import annotations

from collections.abc import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gtk  # noqa: E402

from ..models import AppConfig, Profile  # noqa: E402
from ..profiles import (  # noqa: E402
    capture_current_profile,
    delete_profile,
    get_profile,
    upsert_profile,
)


class ProfilesDialog(Adw.Window):
    """Save, update, delete, and apply named multi-monitor setups."""

    def __init__(
        self,
        parent: Gtk.Window,
        config: AppConfig,
        *,
        on_changed: Callable[[], None],
        on_apply: Callable[[str], tuple[bool, str]],
    ) -> None:
        super().__init__(transient_for=parent, modal=True)
        self.set_title("Profiles & presets")
        self.set_default_size(560, 480)
        self.set_size_request(440, 360)

        self._config = config
        self._on_changed = on_changed
        self._on_apply = on_apply
        self._rows: list[Adw.ActionRow] = []

        self._build_ui()
        self._rebuild_rows()

    def _build_ui(self) -> None:
        self._toast_overlay = Adw.ToastOverlay()
        self.set_content(self._toast_overlay)

        toolbar_view = Adw.ToolbarView()
        self._toast_overlay.set_child(toolbar_view)

        header = Adw.HeaderBar()
        header.set_title_widget(
            Adw.WindowTitle(
                title="Profiles & presets",
                subtitle="Save and switch multi-monitor setups",
            )
        )
        toolbar_view.add_top_bar(header)

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)

        clamp = Adw.Clamp()
        clamp.set_maximum_size(520)
        clamp.set_margin_top(16)
        clamp.set_margin_bottom(24)
        clamp.set_margin_start(16)
        clamp.set_margin_end(16)

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=20)

        # Save current setup group
        save_group = Adw.PreferencesGroup(
            title="Save current setup",
            description="Snapshots active wallpapers, audio source, playlists, and span mode.",
        )
        self._name_entry = Adw.EntryRow(title="Profile name")
        self._name_entry.set_show_apply_button(False)
        self._name_entry.connect("entry-activated", self._on_save_new)

        save_btn = Gtk.Button(label="Save current")
        save_btn.add_css_class("suggested-action")
        save_btn.add_css_class("action-btn")
        save_btn.set_valign(Gtk.Align.CENTER)
        save_btn.connect("clicked", self._on_save_new)
        self._name_entry.add_suffix(save_btn)
        save_group.add(self._name_entry)
        content.append(save_group)

        # Saved profiles list
        self._list_group = Adw.PreferencesGroup(title="Saved profiles")
        content.append(self._list_group)

        clamp.set_child(content)
        scrolled.set_child(clamp)
        toolbar_view.set_content(scrolled)

    @staticmethod
    def _format_subtitle(profile: Profile) -> str:
        parts: list[str] = []
        if profile.span_mode and profile.span_wallpaper_id:
            parts.append("Span mode")
        else:
            n = len(profile.wallpapers)
            parts.append(f"{n} display" if n == 1 else f"{n} displays")
        if profile.audio_monitor:
            parts.append(f"Audio: {profile.audio_monitor}")
        if profile.active_playlists:
            p = len(profile.active_playlists)
            parts.append(f"{p} playlist" if p == 1 else f"{p} playlists")
        return " · ".join(parts)

    def _rebuild_rows(self) -> None:
        for row in self._rows:
            self._list_group.remove(row)
        self._rows.clear()

        if not self._config.profiles:
            empty_row = Adw.ActionRow(
                title="No profiles saved yet",
                subtitle="Enter a name above (e.g. Work, Gaming, Night) and save your setup.",
            )
            self._list_group.add(empty_row)
            self._rows.append(empty_row)
            return

        for profile in self._config.profiles:
            is_active = self._config.active_profile == profile.name
            title = f"{profile.name} (Active)" if is_active else profile.name
            row = Adw.ActionRow(
                title=title,
                subtitle=self._format_subtitle(profile),
            )

            apply_btn = Gtk.Button(label="Apply")
            apply_btn.add_css_class("action-btn")
            if not is_active:
                apply_btn.add_css_class("suggested-action")
            apply_btn.set_valign(Gtk.Align.CENTER)
            apply_btn.connect("clicked", self._on_apply_clicked, profile.name)
            row.add_suffix(apply_btn)

            update_btn = Gtk.Button(icon_name="document-save-symbolic")
            update_btn.add_css_class("flat")
            update_btn.set_valign(Gtk.Align.CENTER)
            update_btn.set_tooltip_text("Overwrite with current setup")
            update_btn.connect("clicked", self._on_update_clicked, profile.name)
            row.add_suffix(update_btn)

            del_btn = Gtk.Button(icon_name="user-trash-symbolic")
            del_btn.add_css_class("flat")
            del_btn.set_valign(Gtk.Align.CENTER)
            del_btn.set_tooltip_text("Delete profile")
            del_btn.connect("clicked", self._on_delete_clicked, profile.name)
            row.add_suffix(del_btn)

            self._list_group.add(row)
            self._rows.append(row)

    def _on_save_new(self, *_args: object) -> None:
        name = self._name_entry.get_text().strip()
        if not name:
            self._show_toast("Please enter a profile name")
            return
        if get_profile(self._config, name) is not None:
            self._show_toast("A profile with that name already exists")
            return
        profile = capture_current_profile(self._config, name)
        upsert_profile(self._config, profile)
        self._config.active_profile = name
        self._name_entry.set_text("")
        self._on_changed()
        self._rebuild_rows()
        self._show_toast(f"Saved profile {name}")

    def _on_update_clicked(self, _btn: Gtk.Button, name: str) -> None:
        profile = capture_current_profile(self._config, name)
        upsert_profile(self._config, profile, previous_name=name)
        self._config.active_profile = name
        self._on_changed()
        self._rebuild_rows()
        self._show_toast(f"Updated {name}")

    def _on_apply_clicked(self, _btn: Gtk.Button, name: str) -> None:
        ok, msg = self._on_apply(name)
        self._rebuild_rows()
        self._show_toast(msg if msg else (f"Applied {name}" if ok else f"Failed to apply {name}"))

    def _on_delete_clicked(self, _btn: Gtk.Button, name: str) -> None:
        if delete_profile(self._config, name):
            self._on_changed()
            self._rebuild_rows()
            self._show_toast(f"Deleted {name}")

    def _show_toast(self, message: str) -> None:
        toast = Adw.Toast.new(message)
        toast.set_use_markup(False)
        toast.set_timeout(2)
        self._toast_overlay.add_toast(toast)
