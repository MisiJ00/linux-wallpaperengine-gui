"""Preview card widget for a single Steam Workshop wallpaper."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("GdkPixbuf", "2.0")

from gi.repository import Gdk, GdkPixbuf, GLib, Gtk, Pango  # noqa: E402

from ..models import Wallpaper  # noqa: E402

CARD_WIDTH = 240
PREVIEW_HEIGHT = 135

_THUMBNAIL_EXECUTOR = ThreadPoolExecutor(max_workers=4, thread_name_prefix="we-thumb")


class WallpaperCard(Gtk.Box):
    """Displays a wallpaper thumbnail, type badge, title, and active status."""

    def __init__(self, wallpaper: Wallpaper, is_active: bool = False) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.wallpaper = wallpaper
        self._destroyed = False

        self.set_size_request(CARD_WIDTH, -1)
        self.set_hexpand(False)
        self.set_vexpand(False)
        self.add_css_class("wallpaper-card")
        self.set_tooltip_text(self._build_tooltip())

        # Preview overlay (16:9)
        overlay = Gtk.Overlay()
        overlay.set_size_request(CARD_WIDTH, PREVIEW_HEIGHT)
        overlay.add_css_class("preview-container")
        overlay.set_overflow(Gtk.Overflow.HIDDEN)

        self._picture = Gtk.Picture()
        self._picture.set_size_request(CARD_WIDTH, PREVIEW_HEIGHT)
        self._picture.set_content_fit(Gtk.ContentFit.COVER)
        self._picture.set_can_shrink(True)

        self._fallback_icon = Gtk.Image.new_from_icon_name("image-x-generic-symbolic")
        self._fallback_icon.set_pixel_size(40)
        self._fallback_icon.set_opacity(0.35)
        self._fallback_icon.set_halign(Gtk.Align.CENTER)
        self._fallback_icon.set_valign(Gtk.Align.CENTER)

        self._preview_stack = Gtk.Stack()
        self._preview_stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self._preview_stack.set_transition_duration(180)
        self._preview_stack.add_named(self._fallback_icon, "fallback")
        self._preview_stack.add_named(self._picture, "image")
        self._preview_stack.set_visible_child_name("fallback")

        overlay.set_child(self._preview_stack)

        # Type badge (top-right)
        badge = Gtk.Label(label=wallpaper.display_type.upper())
        badge.add_css_class("type-badge")
        if wallpaper.wallpaper_type in ("scene", "video", "web"):
            badge.add_css_class(wallpaper.wallpaper_type)
        badge.set_halign(Gtk.Align.END)
        badge.set_valign(Gtk.Align.START)
        overlay.add_overlay(badge)

        # Active badge (top-left)
        self._active_badge = Gtk.Label(label="ACTIVE")
        self._active_badge.add_css_class("active-badge")
        self._active_badge.set_halign(Gtk.Align.START)
        self._active_badge.set_valign(Gtk.Align.START)
        overlay.add_overlay(self._active_badge)

        self.append(overlay)

        # Metadata area
        meta = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        meta.add_css_class("card-meta")

        title_label = Gtk.Label(label=wallpaper.title)
        title_label.add_css_class("card-title")
        title_label.set_xalign(0)
        title_label.set_ellipsize(Pango.EllipsizeMode.END)
        title_label.set_max_width_chars(24)
        title_label.set_lines(1)
        meta.append(title_label)

        subtitle_text = f"ID: {wallpaper.id}"
        if wallpaper.tags:
            subtitle_text = " · ".join(wallpaper.tags[:2])
        subtitle_label = Gtk.Label(label=subtitle_text)
        subtitle_label.add_css_class("card-subtitle")
        subtitle_label.set_xalign(0)
        subtitle_label.set_ellipsize(Pango.EllipsizeMode.END)
        subtitle_label.set_max_width_chars(28)
        meta.append(subtitle_label)

        self.append(meta)

        self.set_active(is_active)
        self.connect("destroy", self._on_destroy)
        self._load_thumbnail_async()

    def _build_tooltip(self) -> str:
        lines = [self.wallpaper.title, f"Type: {self.wallpaper.display_type}  |  ID: {self.wallpaper.id}"]
        if self.wallpaper.tags:
            lines.append("Tags: " + ", ".join(self.wallpaper.tags[:5]))
        return "\n".join(lines)

    def _on_destroy(self, *_args: object) -> None:
        self._destroyed = True

    def set_active(self, active: bool) -> None:
        self._active_badge.set_visible(active)
        if active:
            self.add_css_class("active")
        else:
            self.remove_css_class("active")

    def _load_thumbnail_async(self) -> None:
        preview = self.wallpaper.preview_path
        if preview is None:
            return

        def worker() -> None:
            try:
                pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(
                    str(preview),
                    CARD_WIDTH * 2,
                    PREVIEW_HEIGHT * 2,
                    True,
                )
                if pixbuf is not None:
                    texture = Gdk.Texture.new_for_pixbuf(pixbuf)
                    GLib.idle_add(self._apply_texture, texture)
            except Exception:
                return

        _THUMBNAIL_EXECUTOR.submit(worker)

    def _apply_texture(self, texture: Gdk.Texture) -> bool:
        if not self._destroyed:
            self._picture.set_paintable(texture)
            self._preview_stack.set_visible_child_name("image")
        return False
