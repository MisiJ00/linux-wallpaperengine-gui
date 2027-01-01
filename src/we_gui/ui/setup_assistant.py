"""Built-in setup assistant dialog for linux-wallpaperengine binary and Steam Workshop paths."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gdk, Gio, Gtk, Pango  # noqa: E402

from ..engine import detect_monitors, find_engine_binary, resolve_backend  # noqa: E402
from ..kde_backend import find_kde_plugin, is_kde_plasma_session  # noqa: E402
from ..models import AppConfig  # noqa: E402
from ..scanner import get_workshop_dirs  # noqa: E402

BACKEND_OPTIONS: tuple[tuple[str, str], ...] = (
    ("auto", "Automatic (KDE plugin on Plasma, CLI elsewhere)"),
    ("kde-plugin", "KDE Plasma plugin (wallpaper-engine-kde-plugin)"),
    ("cli", "linux-wallpaperengine CLI"),
)

KDE_INSTALL_COMMANDS = (
    "sudo dnf copr enable captsilver666/wallpaper-engine-kde-plugin\n"
    "sudo dnf install wallpaper-engine-kde-plugin-qt6\n"
    "systemctl --user restart plasma-plasmashell.service"
)

BUILD_COMMANDS = (
    "git clone --recurse-submodules https://github.com/Almamu/linux-wallpaperengine.git\n"
    "cd linux-wallpaperengine && mkdir -p build && cd build\n"
    "cmake -DCMAKE_BUILD_TYPE=Release ..\n"
    "make -j$(nproc)"
)


class SetupAssistantDialog(Adw.Window):
    """Guides users through locating linux-wallpaperengine and Steam Workshop directories."""

    def __init__(
        self,
        parent: Gtk.Window,
        config: AppConfig,
        on_saved: Callable[[], None],
    ) -> None:
        super().__init__(transient_for=parent, modal=True)
        self.set_title("Setup assistant")
        self.set_default_size(560, 560)
        self.set_size_request(440, 420)

        self._config = config
        self._on_saved = on_saved

        self._build_ui()
        self._refresh_status()

    def _build_ui(self) -> None:
        self._toast_overlay = Adw.ToastOverlay()
        self.set_content(self._toast_overlay)

        toolbar_view = Adw.ToolbarView()
        self._toast_overlay.set_child(toolbar_view)

        header = Adw.HeaderBar()
        header.set_title_widget(Adw.WindowTitle(title="Setup assistant", subtitle="Environment & paths"))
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

        # 1. System status group
        status_group = Adw.PreferencesGroup(title="System check")

        self._backend_status_row = Adw.ActionRow(title="Active backend")
        self._backend_status_icon = Gtk.Image()
        self._backend_status_row.add_prefix(self._backend_status_icon)
        status_group.add(self._backend_status_row)

        self._kde_plugin_row = Adw.ActionRow(title="KDE Plasma plugin")
        self._kde_plugin_status_icon = Gtk.Image()
        self._kde_plugin_row.add_prefix(self._kde_plugin_status_icon)
        status_group.add(self._kde_plugin_row)

        self._binary_row = Adw.ActionRow(title="linux-wallpaperengine")
        self._binary_status_icon = Gtk.Image()
        self._binary_row.add_prefix(self._binary_status_icon)
        status_group.add(self._binary_row)

        self._workshop_row = Adw.ActionRow(title="Steam Workshop (App ID 431960)")
        self._workshop_status_icon = Gtk.Image()
        self._workshop_row.add_prefix(self._workshop_status_icon)
        status_group.add(self._workshop_row)

        self._display_row = Adw.ActionRow(title="Connected displays")
        self._display_status_icon = Gtk.Image()
        self._display_row.add_prefix(self._display_status_icon)
        status_group.add(self._display_row)

        content.append(status_group)

        # 2. Backend selector group
        backend_group = Adw.PreferencesGroup(
            title="Rendering backend",
            description="Automatic mode uses the native Plasma plugin on KDE and linux-wallpaperengine elsewhere",
        )
        self._backend_combo = Adw.ComboRow(title="Backend")
        self._backend_combo.set_model(Gtk.StringList.new([label for _val, label in BACKEND_OPTIONS]))
        current_idx = next(
            (i for i, (val, _lbl) in enumerate(BACKEND_OPTIONS) if val == self._config.backend),
            0,
        )
        self._backend_combo.set_selected(current_idx)
        self._backend_combo.connect("notify::selected", self._on_backend_selected)
        backend_group.add(self._backend_combo)
        content.append(backend_group)

        # 2. Engine binary path group
        binary_group = Adw.PreferencesGroup(
            title="Engine binary",
            description="Leave empty to auto-detect linux-wallpaperengine from PATH",
        )

        self._binary_entry = Adw.EntryRow(title="Custom binary path")
        self._binary_entry.set_text(self._config.binary_path)
        self._binary_entry.connect("apply", self._on_binary_entry_changed)

        browse_bin_btn = Gtk.Button(icon_name="folder-open-symbolic")
        browse_bin_btn.add_css_class("flat")
        browse_bin_btn.set_valign(Gtk.Align.CENTER)
        browse_bin_btn.set_tooltip_text("Choose linux-wallpaperengine executable")
        browse_bin_btn.connect("clicked", self._on_browse_binary)
        self._binary_entry.add_suffix(browse_bin_btn)

        clear_bin_btn = Gtk.Button(icon_name="edit-clear-symbolic")
        clear_bin_btn.add_css_class("flat")
        clear_bin_btn.set_valign(Gtk.Align.CENTER)
        clear_bin_btn.set_tooltip_text("Reset to auto-detect")
        clear_bin_btn.connect("clicked", self._on_clear_binary)
        self._binary_entry.add_suffix(clear_bin_btn)

        binary_group.add(self._binary_entry)
        content.append(binary_group)

        # 3. Custom Workshop directories group
        self._dirs_group = Adw.PreferencesGroup(
            title="Extra Workshop directories",
            description="Optional folders if your Steam library is mounted in a custom location",
        )
        add_dir_btn = Gtk.Button(label="Add folder")
        add_dir_btn.add_css_class("flat")
        add_dir_btn.connect("clicked", self._on_add_workshop_dir)
        self._dirs_group.set_header_suffix(add_dir_btn)

        self._dir_rows: list[Adw.ActionRow] = []
        content.append(self._dirs_group)

        # 4. Build / install instructions helper
        is_kde = is_kde_plasma_session()
        install_title = (
            "Install KDE Plasma plugin (Fedora)" if is_kde else "Build linux-wallpaperengine from source"
        )
        install_desc = (
            "Run these commands in a terminal if the Plasma plugin is not installed yet"
            if is_kde
            else "If the binary is not installed yet, run these commands in a terminal"
        )
        self._install_commands = KDE_INSTALL_COMMANDS if is_kde else BUILD_COMMANDS
        install_group = Adw.PreferencesGroup(
            title=install_title,
            description=install_desc,
        )

        copy_btn = Gtk.Button(icon_name="edit-copy-symbolic")
        copy_btn.add_css_class("flat")
        copy_btn.set_tooltip_text("Copy commands")
        copy_btn.connect("clicked", self._on_copy_build_commands)
        install_group.set_header_suffix(copy_btn)

        cmd_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        cmd_box.add_css_class("inspector-group")
        cmd_lbl = Gtk.Label(label=self._install_commands)
        cmd_lbl.set_xalign(0)
        cmd_lbl.set_selectable(True)
        cmd_lbl.set_wrap(True)
        cmd_lbl.set_wrap_mode(Pango.WrapMode.CHAR)
        cmd_lbl.add_css_class("monospace")
        cmd_lbl.add_css_class("settings-value")
        cmd_box.append(cmd_lbl)
        install_group.add(cmd_box)

        content.append(install_group)

        # Footer action bar
        footer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        footer.set_halign(Gtk.Align.END)

        done_btn = Gtk.Button(label="Done")
        done_btn.add_css_class("suggested-action")
        done_btn.add_css_class("action-btn")
        done_btn.connect("clicked", self._on_done_clicked)
        footer.append(done_btn)
        content.append(footer)

        clamp.set_child(content)
        scrolled.set_child(clamp)
        toolbar_view.set_content(scrolled)

    def _refresh_status(self) -> None:
        resolved = resolve_backend(self._config.backend, self._config.binary_path)
        kde_plugin = find_kde_plugin()
        binary = find_engine_binary(self._config.binary_path)

        if resolved == "kde-plugin":
            if kde_plugin is not None:
                ver = f" v{kde_plugin.version}" if kde_plugin.version else ""
                self._backend_status_row.set_subtitle(f"KDE Plasma plugin ({kde_plugin.plugin_id}{ver})")
                self._backend_status_icon.set_from_icon_name("emblem-ok-symbolic")
            else:
                self._backend_status_row.set_subtitle("KDE Plasma plugin selected, but not installed")
                self._backend_status_icon.set_from_icon_name("dialog-warning-symbolic")
        else:
            if binary is not None:
                self._backend_status_row.set_subtitle("linux-wallpaperengine CLI")
                self._backend_status_icon.set_from_icon_name("emblem-ok-symbolic")
            else:
                self._backend_status_row.set_subtitle("linux-wallpaperengine CLI selected, but binary missing")
                self._backend_status_icon.set_from_icon_name("dialog-warning-symbolic")

        if kde_plugin is not None:
            ver = f" (v{kde_plugin.version})" if kde_plugin.version else ""
            self._kde_plugin_row.set_subtitle(f"{kde_plugin.plugin_id}{ver}")
            self._kde_plugin_status_icon.set_from_icon_name("emblem-ok-symbolic")
        else:
            self._kde_plugin_row.set_subtitle(
                "Not installed — recommended on KDE Plasma"
                if is_kde_plasma_session()
                else "Not installed (only needed on KDE Plasma)"
            )
            self._kde_plugin_status_icon.set_from_icon_name(
                "dialog-warning-symbolic" if is_kde_plasma_session() else "emblem-default-symbolic"
            )

        if binary is not None:
            self._binary_row.set_subtitle(str(binary))
            self._binary_status_icon.set_from_icon_name("emblem-ok-symbolic")
        else:
            self._binary_row.set_subtitle("Not found — select a binary below or build from source")
            self._binary_status_icon.set_from_icon_name("dialog-warning-symbolic")

        dirs = get_workshop_dirs(self._config.custom_workshop_dirs)
        if dirs:
            self._workshop_row.set_subtitle(f"{len(dirs)} folder(s) detected · {dirs[0]}")
            self._workshop_status_icon.set_from_icon_name("emblem-ok-symbolic")
        else:
            self._workshop_row.set_subtitle("No Workshop folder detected yet")
            self._workshop_status_icon.set_from_icon_name("dialog-warning-symbolic")

        monitors = detect_monitors()
        if monitors:
            names = ", ".join(m.name for m in monitors)
            self._display_row.set_subtitle(names)
            self._display_status_icon.set_from_icon_name("emblem-ok-symbolic")
        else:
            self._display_row.set_subtitle("No displays detected (will default to DP-1)")
            self._display_status_icon.set_from_icon_name("dialog-warning-symbolic")

        self._rebuild_custom_dir_rows()

    def _rebuild_custom_dir_rows(self) -> None:
        for row in self._dir_rows:
            self._dirs_group.remove(row)
        self._dir_rows.clear()

        if not self._config.custom_workshop_dirs:
            empty_row = Adw.ActionRow(title="No custom folders added")
            self._dirs_group.add(empty_row)
            self._dir_rows.append(empty_row)
            return

        for directory in list(self._config.custom_workshop_dirs):
            row = Adw.ActionRow(title=directory)
            rm_btn = Gtk.Button(icon_name="user-trash-symbolic")
            rm_btn.add_css_class("flat")
            rm_btn.set_valign(Gtk.Align.CENTER)
            rm_btn.set_tooltip_text("Remove folder")
            rm_btn.connect("clicked", self._on_remove_workshop_dir, directory)
            row.add_suffix(rm_btn)
            self._dirs_group.add(row)
            self._dir_rows.append(row)

    def _on_backend_selected(self, combo: Adw.ComboRow, _pspec: object) -> None:
        idx = combo.get_selected()
        if 0 <= idx < len(BACKEND_OPTIONS):
            self._config.backend = BACKEND_OPTIONS[idx][0]  # type: ignore[assignment]
            self._refresh_status()

    def _on_binary_entry_changed(self, *_args: object) -> None:
        self._config.binary_path = self._binary_entry.get_text().strip()
        self._refresh_status()

    def _on_clear_binary(self, *_args: object) -> None:
        self._binary_entry.set_text("")
        self._config.binary_path = ""
        self._refresh_status()

    def _on_browse_binary(self, *_args: object) -> None:
        dialog = Gtk.FileDialog(title="Select linux-wallpaperengine binary")
        dialog.open(self, None, self._on_binary_selected)

    def _on_binary_selected(self, dialog: Gtk.FileDialog, result: Gio.AsyncResult) -> None:
        try:
            gfile = dialog.open_finish(result)
        except Exception:
            return
        if gfile is None:
            return
        path = gfile.get_path()
        if path:
            self._binary_entry.set_text(path)
            self._config.binary_path = path
            self._refresh_status()

    def _on_add_workshop_dir(self, *_args: object) -> None:
        dialog = Gtk.FileDialog(title="Select Steam Workshop 431960 folder")
        dialog.select_folder(self, None, self._on_workshop_dir_selected)

    def _on_workshop_dir_selected(self, dialog: Gtk.FileDialog, result: Gio.AsyncResult) -> None:
        try:
            gfile = dialog.select_folder_finish(result)
        except Exception:
            return
        if gfile is None:
            return
        path = gfile.get_path()
        if path and path not in self._config.custom_workshop_dirs:
            self._config.custom_workshop_dirs.append(str(Path(path)))
            self._refresh_status()

    def _on_remove_workshop_dir(self, _btn: Gtk.Button, directory: str) -> None:
        if directory in self._config.custom_workshop_dirs:
            self._config.custom_workshop_dirs.remove(directory)
            self._refresh_status()

    def _on_copy_build_commands(self, *_args: object) -> None:
        display = Gdk.Display.get_default()
        if display is not None:
            display.get_clipboard().set(self._install_commands)
            toast = Adw.Toast.new("Commands copied")
            toast.set_use_markup(False)
            toast.set_timeout(2)
            self._toast_overlay.add_toast(toast)

    def _on_done_clicked(self, *_args: object) -> None:
        self._config.binary_path = self._binary_entry.get_text().strip()
        self._on_saved()
        self.close()
