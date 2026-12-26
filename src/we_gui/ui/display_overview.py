"""Compact Wallpaper Engine-style multi-monitor overview bar."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("GdkPixbuf", "2.0")

from gi.repository import Gdk, GdkPixbuf, GLib, Gtk, Pango  # noqa: E402

from ..models import Monitor, Wallpaper  # noqa: E402
from .wallpaper_card import CoverThumbnailPaintable, _SHUTDOWN_EVENT, _THUMBNAIL_EXECUTOR  # noqa: E402

TILE_PREVIEW_W = 88
TILE_PREVIEW_H = 50


def sort_monitors_spatial(monitors: list[Monitor]) -> list[Monitor]:
    """Sort monitors left-to-right, top-to-bottom by layout position."""
    return sorted(monitors, key=lambda m: (m.x, m.y, m.name))


def format_display_tile_summary(
    monitor: Monitor,
    wallpaper: Wallpaper | None,
    *,
    is_audio_owner: bool,
    span_mode: bool,
) -> tuple[str, str]:
    """Return (resolution_label, wallpaper_subtitle) for a display overview tile."""
    res = f"{monitor.width}×{monitor.height}" if (monitor.width > 0 and monitor.height > 0) else ""
    if wallpaper is not None:
        subtitle = f"Span · {wallpaper.title}" if span_mode else wallpaper.title
    else:
        subtitle = "No wallpaper"
    _ = is_audio_owner
    return res, subtitle


class DisplayTile(Gtk.Button):
    """Clickable mini-monitor card displaying a display's active wallpaper thumbnail."""

    def __init__(self, monitor: Monitor, on_click: Callable[[str], None]) -> None:
        super().__init__()
        self._monitor_name = monitor.name
        self._preview_path: Path | None = None
        self._destroyed = False

        self.add_css_class("display-tile")
        self.set_focus_on_click(False)
        self.connect("clicked", lambda *_: on_click(self._monitor_name))
        self.connect("destroy", self._on_destroy)

        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        row.set_valign(Gtk.Align.CENTER)

        # Fixed 16:9 mini preview
        overlay = Gtk.Overlay()
        overlay.set_size_request(TILE_PREVIEW_W, TILE_PREVIEW_H)
        overlay.add_css_class("display-tile-preview")
        overlay.set_overflow(Gtk.Overflow.HIDDEN)

        self._fallback_icon = Gtk.Image.new_from_icon_name("video-display-symbolic")
        self._fallback_icon.set_pixel_size(18)
        self._fallback_icon.set_opacity(0.42)
        self._fallback_icon.set_halign(Gtk.Align.CENTER)
        self._fallback_icon.set_valign(Gtk.Align.CENTER)

        self._picture = Gtk.Picture()
        self._picture.set_size_request(TILE_PREVIEW_W, TILE_PREVIEW_H)
        self._picture.set_content_fit(Gtk.ContentFit.FILL)
        self._picture.set_can_shrink(True)
        self._paintable = CoverThumbnailPaintable(TILE_PREVIEW_W, TILE_PREVIEW_H)
        self._picture.set_paintable(self._paintable)

        self._stack = Gtk.Stack()
        self._stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self._stack.set_transition_duration(120)
        self._stack.add_named(self._fallback_icon, "fallback")
        self._stack.add_named(self._picture, "image")
        self._stack.set_visible_child_name("fallback")
        overlay.set_child(self._stack)
        row.append(overlay)

        # Monitor identity + active wallpaper title
        info = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        info.set_valign(Gtk.Align.CENTER)

        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self._live_dot = Gtk.Box()
        self._live_dot.add_css_class("live-dot")
        self._live_dot.set_valign(Gtk.Align.CENTER)
        top.append(self._live_dot)

        self._name_lbl = Gtk.Label(label=monitor.name)
        self._name_lbl.add_css_class("display-tile-name")
        self._name_lbl.set_xalign(0)
        top.append(self._name_lbl)

        self._res_lbl = Gtk.Label(label="")
        self._res_lbl.add_css_class("display-tile-res")
        self._res_lbl.set_xalign(0)
        self._res_lbl.set_visible(False)
        top.append(self._res_lbl)

        self._audio_icon = Gtk.Image.new_from_icon_name("audio-volume-high-symbolic")
        self._audio_icon.set_pixel_size(12)
        self._audio_icon.set_opacity(0.75)
        self._audio_icon.set_visible(False)
        top.append(self._audio_icon)
        info.append(top)

        self._wp_lbl = Gtk.Label(label="No wallpaper")
        self._wp_lbl.add_css_class("display-tile-wp")
        self._wp_lbl.set_xalign(0)
        self._wp_lbl.set_ellipsize(Pango.EllipsizeMode.END)
        self._wp_lbl.set_max_width_chars(22)
        info.append(self._wp_lbl)

        row.append(info)
        self.set_child(row)

    def _on_destroy(self, *_args: object) -> None:
        self._destroyed = True

    def update(
        self,
        monitor: Monitor,
        wallpaper: Wallpaper | None,
        *,
        is_selected: bool,
        is_audio_owner: bool,
        span_mode: bool,
    ) -> None:
        self._monitor_name = monitor.name
        res, subtitle = format_display_tile_summary(
            monitor, wallpaper, is_audio_owner=is_audio_owner, span_mode=span_mode
        )
        self._name_lbl.set_label(monitor.name)
        self._res_lbl.set_label(res)
        self._res_lbl.set_visible(bool(res))
        self._wp_lbl.set_label(subtitle)
        self._live_dot.set_visible(wallpaper is not None)
        self._audio_icon.set_visible(is_audio_owner and wallpaper is not None)

        if is_selected:
            self.add_css_class("selected")
        else:
            self.remove_css_class("selected")
        if wallpaper is not None:
            self.add_css_class("active")
        else:
            self.remove_css_class("active")

        tip_lines = [monitor.name + (f" ({res})" if res else ""), subtitle]
        if is_audio_owner and wallpaper is not None:
            tip_lines.append("Audio output enabled")
        self.set_tooltip_text("\n".join(tip_lines))

        new_preview = wallpaper.preview_path if wallpaper is not None else None
        if new_preview != self._preview_path:
            self._preview_path = new_preview
            self._load_preview(new_preview)

    def _load_preview(self, preview: Path | None) -> None:
        if preview is None or _SHUTDOWN_EVENT.is_set():
            self._paintable.set_texture(None)
            self._stack.set_visible_child_name("fallback")
            return

        target_path = preview

        def worker() -> None:
            if self._destroyed or _SHUTDOWN_EVENT.is_set():
                return
            try:
                pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(
                    str(target_path),
                    TILE_PREVIEW_W * 2,
                    TILE_PREVIEW_H * 2,
                    True,
                )
                if pixbuf is not None and not self._destroyed and not _SHUTDOWN_EVENT.is_set():
                    GLib.idle_add(self._apply_pixbuf, target_path, pixbuf)
            except Exception:
                return

        try:
            _THUMBNAIL_EXECUTOR.submit(worker)
        except RuntimeError:
            return

    def _apply_pixbuf(self, target_path: Path, pixbuf: GdkPixbuf.Pixbuf) -> bool:
        if not self._destroyed and self._preview_path == target_path and not _SHUTDOWN_EVENT.is_set():
            self._paintable.set_texture(Gdk.Texture.new_for_pixbuf(pixbuf))
            self._stack.set_visible_child_name("image")
        return False


class DisplayOverviewBar(Gtk.Box):
    """Collapsible horizontal strip summarizing each display and its selected wallpaper."""

    def __init__(self, on_select_monitor: Callable[[str], None]) -> None:
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self._on_select_monitor = on_select_monitor
        self._tiles: dict[str, DisplayTile] = {}
        self._tile_order: list[str] = []
        self._collapsed = False

        self.add_css_class("display-overview-bar")

        self._scroll = Gtk.ScrolledWindow()
        self._scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.NEVER)
        self._scroll.set_hexpand(True)

        self._tiles_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self._tiles_box.set_valign(Gtk.Align.CENTER)
        self._scroll.set_child(self._tiles_box)
        self.append(self._scroll)

        self._collapsed_label = Gtk.Label(label="")
        self._collapsed_label.add_css_class("display-overview-collapsed")
        self._collapsed_label.set_xalign(0)
        self._collapsed_label.set_hexpand(True)
        self._collapsed_label.set_ellipsize(Pango.EllipsizeMode.END)
        self._collapsed_label.set_visible(False)
        self.append(self._collapsed_label)

        self._toggle_btn = Gtk.Button(icon_name="pan-up-symbolic")
        self._toggle_btn.add_css_class("flat")
        self._toggle_btn.set_valign(Gtk.Align.CENTER)
        self._toggle_btn.set_tooltip_text("Collapse display overview")
        self._toggle_btn.connect("clicked", self._on_toggle_collapsed)
        self.append(self._toggle_btn)

    def _on_toggle_collapsed(self, *_args: object) -> None:
        self._collapsed = not self._collapsed
        self._scroll.set_visible(not self._collapsed)
        self._collapsed_label.set_visible(self._collapsed)
        self._toggle_btn.set_icon_name(
            "pan-down-symbolic" if self._collapsed else "pan-up-symbolic"
        )
        self._toggle_btn.set_tooltip_text(
            "Expand display overview" if self._collapsed else "Collapse display overview"
        )

    def update(
        self,
        monitors: list[Monitor],
        active_wallpapers: dict[str, str],
        wallpapers_by_id: dict[str, Wallpaper],
        *,
        selected_monitor: str,
        audio_monitor: str,
        span_mode: bool,
        engine_running: bool,
    ) -> None:
        ordered = sort_monitors_spatial(monitors) if monitors else [
            Monitor(name=selected_monitor, is_primary=True)
        ]
        new_order = [m.name for m in ordered]
        if new_order != self._tile_order:
            while (child := self._tiles_box.get_first_child()) is not None:
                self._tiles_box.remove(child)
            self._tiles.clear()
            self._tile_order = new_order
            for mon in ordered:
                tile = DisplayTile(mon, self._on_select_monitor)
                self._tiles[mon.name] = tile
                self._tiles_box.append(tile)

        summary_parts: list[str] = []
        for mon in ordered:
            wp_id = active_wallpapers.get(mon.name) if engine_running else None
            wp = wallpapers_by_id.get(wp_id) if wp_id else None
            tile = self._tiles.get(mon.name)
            if tile is not None:
                tile.update(
                    mon,
                    wp,
                    is_selected=(mon.name == selected_monitor),
                    is_audio_owner=(mon.name == audio_monitor),
                    span_mode=(span_mode and wp is not None),
                )
            _, sub = format_display_tile_summary(
                mon, wp, is_audio_owner=(mon.name == audio_monitor), span_mode=span_mode
            )
            summary_parts.append(f"{mon.name} ({sub})")

        self._collapsed_label.set_label("Displays: " + " · ".join(summary_parts))
