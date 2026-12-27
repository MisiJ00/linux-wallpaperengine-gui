"""Preview card widget for a single Steam Workshop wallpaper."""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("GdkPixbuf", "2.0")
gi.require_version("Graphene", "1.0")

from gi.repository import Gdk, GdkPixbuf, GLib, GObject, Graphene, Gtk, Pango  # noqa: E402

from ..models import Wallpaper  # noqa: E402

CARD_WIDTH = 184
PREVIEW_HEIGHT = 104

_SHUTDOWN_EVENT = threading.Event()
_THUMBNAIL_EXECUTOR = ThreadPoolExecutor(max_workers=4, thread_name_prefix="we-thumb")


def shutdown_thumbnail_loader() -> None:
    """Cancel queued thumbnail jobs so the application exits immediately."""
    _SHUTDOWN_EVENT.set()
    _THUMBNAIL_EXECUTOR.shutdown(wait=False, cancel_futures=True)


class CoverThumbnailPaintable(GObject.Object, Gdk.Paintable):
    """Fixed-size cover-cropped paintable that prevents GTK FlowBox hover relayouts."""

    def __init__(self, width: int, height: int) -> None:
        super().__init__()
        self._width = max(1, int(width))
        self._height = max(1, int(height))
        self._texture: Gdk.Texture | None = None

    def set_texture(self, texture: Gdk.Texture | None) -> None:
        self._texture = texture
        self.invalidate_contents()

    def do_get_flags(self) -> Gdk.PaintableFlags:
        return Gdk.PaintableFlags.SIZE

    def do_get_intrinsic_width(self) -> int:
        return self._width

    def do_get_intrinsic_height(self) -> int:
        return self._height

    def do_get_intrinsic_aspect_ratio(self) -> float:
        return float(self._width) / float(self._height)

    def do_snapshot(self, snapshot: Gtk.Snapshot, width: float, height: float) -> None:
        tex = self._texture
        if tex is None or width <= 0 or height <= 0:
            return
        tw = tex.get_intrinsic_width()
        th = tex.get_intrinsic_height()
        if tw <= 0 or th <= 0:
            return
        scale = max(width / tw, height / th)
        draw_w = tw * scale
        draw_h = th * scale
        dx = (width - draw_w) / 2.0
        dy = (height - draw_h) / 2.0

        clip_rect = Graphene.Rect().init(0.0, 0.0, float(width), float(height))
        offset = Graphene.Point().init(float(dx), float(dy))
        snapshot.push_clip(clip_rect)
        snapshot.save()
        snapshot.translate(offset)
        tex.snapshot(snapshot, draw_w, draw_h)
        snapshot.restore()
        snapshot.pop()


class WallpaperCard(Gtk.Box):
    """Displays a wallpaper thumbnail, quiet type tag, title, and live status."""

    def __init__(
        self,
        wallpaper: Wallpaper,
        is_active: bool = False,
        is_favorite: bool = False,
        on_context_menu: Callable[[Wallpaper, WallpaperCard, float, float], None] | None = None,
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.wallpaper = wallpaper
        self._on_context_menu = on_context_menu
        self._destroyed = False
        self._hovered = False
        self._static_texture: Gdk.Texture | None = None
        self._gif_anim: GdkPixbuf.PixbufAnimation | None = None
        self._gif_iter: GdkPixbuf.PixbufAnimationIter | None = None
        self._gif_loading = False
        self._gif_is_static = False
        self._gif_timer_id = 0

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
        self._picture.set_content_fit(Gtk.ContentFit.FILL)
        self._picture.set_can_shrink(True)
        self._paintable = CoverThumbnailPaintable(CARD_WIDTH, PREVIEW_HEIGHT)
        self._picture.set_paintable(self._paintable)

        self._fallback_icon = Gtk.Image.new_from_icon_name("image-x-generic-symbolic")
        self._fallback_icon.set_pixel_size(32)
        self._fallback_icon.set_opacity(0.35)
        self._fallback_icon.set_halign(Gtk.Align.CENTER)
        self._fallback_icon.set_valign(Gtk.Align.CENTER)

        self._preview_stack = Gtk.Stack()
        self._preview_stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self._preview_stack.set_transition_duration(160)
        self._preview_stack.add_named(self._fallback_icon, "fallback")
        self._preview_stack.add_named(self._picture, "image")
        self._preview_stack.set_visible_child_name("fallback")

        overlay.set_child(self._preview_stack)

        # Quiet neutral type tag (top-right, sentence case)
        badge = Gtk.Label(label=wallpaper.display_type)
        badge.add_css_class("type-badge")
        badge.set_halign(Gtk.Align.END)
        badge.set_valign(Gtk.Align.START)
        overlay.add_overlay(badge)

        # Signature live status indicator (top-left)
        self._active_chip = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self._active_chip.add_css_class("active-chip")
        self._active_chip.set_halign(Gtk.Align.START)
        self._active_chip.set_valign(Gtk.Align.START)

        dot = Gtk.Box()
        dot.add_css_class("live-dot")
        dot.set_valign(Gtk.Align.CENTER)
        self._active_chip.append(dot)

        active_label = Gtk.Label(label="Active")
        active_label.add_css_class("active-chip-label")
        self._active_chip.append(active_label)

        overlay.add_overlay(self._active_chip)

        # Subtle favorite badge (bottom-right)
        self._favorite_chip = Gtk.Image.new_from_icon_name("starred-symbolic")
        self._favorite_chip.set_pixel_size(12)
        self._favorite_chip.add_css_class("favorite-chip")
        self._favorite_chip.set_halign(Gtk.Align.END)
        self._favorite_chip.set_valign(Gtk.Align.END)
        overlay.add_overlay(self._favorite_chip)

        self.append(overlay)

        # Metadata area
        meta = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        meta.add_css_class("card-meta")

        title_label = Gtk.Label(label=wallpaper.title)
        title_label.add_css_class("card-title")
        title_label.set_xalign(0)
        title_label.set_ellipsize(Pango.EllipsizeMode.END)
        title_label.set_max_width_chars(20)
        title_label.set_lines(1)
        meta.append(title_label)

        subtitle_text = wallpaper.id
        if wallpaper.tags:
            subtitle_text = " · ".join(wallpaper.tags[:2])
        subtitle_label = Gtk.Label(label=subtitle_text)
        subtitle_label.add_css_class("card-subtitle")
        subtitle_label.set_xalign(0)
        subtitle_label.set_ellipsize(Pango.EllipsizeMode.END)
        subtitle_label.set_max_width_chars(22)
        meta.append(subtitle_label)

        self.append(meta)

        self.set_active(is_active)
        self.set_favorite(is_favorite)
        self.connect("destroy", self._on_destroy)

        if self._is_gif_preview():
            motion = Gtk.EventControllerMotion.new()
            motion.connect("enter", self._on_pointer_enter)
            motion.connect("leave", self._on_pointer_leave)
            self.add_controller(motion)

        if self._on_context_menu is not None:
            right_click = Gtk.GestureClick.new()
            right_click.set_button(3)
            right_click.connect("pressed", self._on_right_click)
            self.add_controller(right_click)

        self._load_thumbnail_async()

    def _on_right_click(
        self, gesture: Gtk.GestureClick, _n_press: int, x: float, y: float
    ) -> None:
        if self._on_context_menu is not None and not self._destroyed:
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)
            self._on_context_menu(self.wallpaper, self, x, y)

    def _build_tooltip(self) -> str:
        lines = [self.wallpaper.title, f"{self.wallpaper.display_type} · {self.wallpaper.id}"]
        if self.wallpaper.tags:
            lines.append(", ".join(self.wallpaper.tags[:5]))
        return "\n".join(lines)

    def _is_gif_preview(self) -> bool:
        preview = self.wallpaper.preview_path
        return preview is not None and preview.suffix.lower() == ".gif"

    def _cancel_gif_timer(self) -> None:
        if self._gif_timer_id:
            GLib.source_remove(self._gif_timer_id)
            self._gif_timer_id = 0

    def _on_destroy(self, *_args: object) -> None:
        self._destroyed = True
        self._hovered = False
        self._cancel_gif_timer()

    def set_favorite(self, favorite: bool) -> None:
        self._favorite_chip.set_visible(favorite)

    def _on_pointer_enter(self, *_args: object) -> None:
        self._hovered = True
        if self._destroyed or self._gif_is_static or _SHUTDOWN_EVENT.is_set():
            return
        if self._gif_anim is not None:
            self._start_gif_playback()
            return
        if self._gif_loading or self.wallpaper.preview_path is None:
            return
        self._gif_loading = True
        preview = self.wallpaper.preview_path

        def worker() -> None:
            if self._destroyed or _SHUTDOWN_EVENT.is_set():
                return
            try:
                anim = GdkPixbuf.PixbufAnimation.new_from_file(str(preview))
                if anim is not None and not self._destroyed and not _SHUTDOWN_EVENT.is_set():
                    GLib.idle_add(self._on_gif_loaded, anim)
            except Exception:
                return

        try:
            _THUMBNAIL_EXECUTOR.submit(worker)
        except RuntimeError:
            self._gif_loading = False

    def _on_gif_loaded(self, anim: GdkPixbuf.PixbufAnimation) -> bool:
        self._gif_loading = False
        if self._destroyed or _SHUTDOWN_EVENT.is_set():
            return False
        if anim.is_static_image():
            self._gif_is_static = True
            return False
        self._gif_anim = anim
        if self._hovered:
            self._start_gif_playback()
        return False

    def _start_gif_playback(self) -> None:
        if self._gif_anim is None or self._destroyed or not self._hovered:
            return
        self._cancel_gif_timer()
        self._gif_iter = self._gif_anim.get_iter(None)
        self._render_gif_frame()

    def _render_gif_frame(self) -> None:
        if self._gif_iter is None or self._destroyed or not self._hovered:
            return
        frame = self._gif_iter.get_pixbuf()
        if frame is not None:
            fw = frame.get_width()
            fh = frame.get_height()
            max_dim = CARD_WIDTH * 2
            if fw > max_dim or fh > max_dim:
                s = min(max_dim / max(1, fw), max_dim / max(1, fh))
                new_w = max(1, round(fw * s))
                new_h = max(1, round(fh * s))
                scaled = frame.scale_simple(new_w, new_h, GdkPixbuf.InterpType.BILINEAR)
                tex = Gdk.Texture.new_for_pixbuf(scaled if scaled is not None else frame)
            else:
                tex = Gdk.Texture.new_for_pixbuf(frame)
            self._paintable.set_texture(tex)
            self._preview_stack.set_visible_child_name("image")
        delay = self._gif_iter.get_delay_time()
        if delay >= 0:
            self._gif_timer_id = GLib.timeout_add(max(40, delay), self._step_gif_frame)

    def _step_gif_frame(self) -> bool:
        self._gif_timer_id = 0
        if self._gif_iter is None or self._destroyed or not self._hovered:
            return False
        self._gif_iter.advance(None)
        self._render_gif_frame()
        return False

    def _on_pointer_leave(self, *_args: object) -> None:
        self._hovered = False
        self._cancel_gif_timer()
        if not self._destroyed and self._static_texture is not None:
            self._paintable.set_texture(self._static_texture)

    def set_active(self, active: bool) -> None:
        self._active_chip.set_visible(active)
        if active:
            self.add_css_class("active")
        else:
            self.remove_css_class("active")

    def _load_thumbnail_async(self) -> None:
        preview = self.wallpaper.preview_path
        if preview is None or _SHUTDOWN_EVENT.is_set():
            return

        def worker() -> None:
            if self._destroyed or _SHUTDOWN_EVENT.is_set():
                return
            try:
                pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(
                    str(preview),
                    CARD_WIDTH * 2,
                    PREVIEW_HEIGHT * 2,
                    True,
                )
                if pixbuf is not None and not self._destroyed and not _SHUTDOWN_EVENT.is_set():
                    GLib.idle_add(self._apply_pixbuf, pixbuf)
            except Exception:
                return

        try:
            _THUMBNAIL_EXECUTOR.submit(worker)
        except RuntimeError:
            return

    def _apply_pixbuf(self, pixbuf: GdkPixbuf.Pixbuf) -> bool:
        if not self._destroyed and not _SHUTDOWN_EVENT.is_set():
            texture = Gdk.Texture.new_for_pixbuf(pixbuf)
            self._static_texture = texture
            if not (self._hovered and self._gif_timer_id):
                self._paintable.set_texture(texture)
                self._preview_stack.set_visible_child_name("image")
        return False
