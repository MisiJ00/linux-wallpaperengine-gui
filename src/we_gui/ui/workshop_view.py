"""In-app Steam Workshop browser view with search, filters, pagination, and inspector."""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
gi.require_version("GdkPixbuf", "2.0")

from gi.repository import Adw, Gdk, GdkPixbuf, Gio, GLib, Gtk, Pango  # noqa: E402

from ..watcher import open_steam_workshop  # noqa: E402
from ..workshop import (  # noqa: E402
    WORKSHOP_CATEGORY_TAGS,
    WORKSHOP_RATING_OPTIONS,
    WORKSHOP_SORT_OPTIONS,
    WorkshopItem,
    browse_workshop,
    fetch_thumbnail_bytes,
    format_count,
    format_file_size,
)
from .wallpaper_card import CARD_WIDTH, PREVIEW_HEIGHT, CoverThumbnailPaintable  # noqa: E402

_WS_SHUTDOWN = threading.Event()
_WS_EXECUTOR = ThreadPoolExecutor(max_workers=4, thread_name_prefix="we-ws-thumb")


def shutdown_workshop_loader() -> None:
    """Cancel queued Workshop thumbnail fetches on application exit."""
    _WS_SHUTDOWN.set()
    _WS_EXECUTOR.shutdown(wait=False, cancel_futures=True)


def _decode_pixbuf_from_bytes(data: bytes) -> GdkPixbuf.Pixbuf | None:
    try:
        loader = GdkPixbuf.PixbufLoader()
        loader.write(data)
        loader.close()
        pixbuf = loader.get_pixbuf()
        if pixbuf is None:
            return None
        w, h = pixbuf.get_width(), pixbuf.get_height()
        max_dim = CARD_WIDTH * 2
        if w > max_dim or h > max_dim:
            s = min(max_dim / max(1, w), max_dim / max(1, h))
            scaled = pixbuf.scale_simple(
                max(1, round(w * s)), max(1, round(h * s)), GdkPixbuf.InterpType.BILINEAR
            )
            return scaled if scaled is not None else pixbuf
        return pixbuf
    except Exception:
        return None


class WorkshopCard(Gtk.Box):
    """Compact 16:9 card matching WallpaperCard proportions using CoverThumbnailPaintable."""

    def __init__(self, item: WorkshopItem, *, is_installed: bool = False) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.item = item
        self._destroyed = False

        self.set_size_request(CARD_WIDTH, -1)
        self.set_hexpand(False)
        self.set_vexpand(False)
        self.add_css_class("wallpaper-card")
        self.set_tooltip_text(self._build_tooltip())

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

        fallback_icon = Gtk.Image.new_from_icon_name("image-x-generic-symbolic")
        fallback_icon.set_pixel_size(32)
        fallback_icon.set_opacity(0.35)
        fallback_icon.set_halign(Gtk.Align.CENTER)
        fallback_icon.set_valign(Gtk.Align.CENTER)

        self._preview_stack = Gtk.Stack()
        self._preview_stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self._preview_stack.set_transition_duration(140)
        self._preview_stack.add_named(fallback_icon, "fallback")
        self._preview_stack.add_named(self._picture, "image")
        self._preview_stack.set_visible_child_name("fallback")
        overlay.set_child(self._preview_stack)

        badge_text = item.display_type or format_file_size(item.file_size)
        if badge_text:
            badge = Gtk.Label(label=badge_text)
            badge.add_css_class("type-badge")
            badge.set_halign(Gtk.Align.END)
            badge.set_valign(Gtk.Align.START)
            overlay.add_overlay(badge)

        self._installed_chip = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self._installed_chip.add_css_class("active-chip")
        self._installed_chip.set_halign(Gtk.Align.START)
        self._installed_chip.set_valign(Gtk.Align.START)
        dot = Gtk.Box()
        dot.add_css_class("live-dot")
        dot.set_valign(Gtk.Align.CENTER)
        self._installed_chip.append(dot)
        inst_lbl = Gtk.Label(label="Installed")
        inst_lbl.add_css_class("active-chip-label")
        self._installed_chip.append(inst_lbl)
        overlay.add_overlay(self._installed_chip)

        self.append(overlay)

        meta = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        meta.add_css_class("card-meta")

        title_lbl = Gtk.Label(label=item.title)
        title_lbl.add_css_class("card-title")
        title_lbl.set_xalign(0)
        title_lbl.set_ellipsize(Pango.EllipsizeMode.END)
        title_lbl.set_max_width_chars(20)
        title_lbl.set_lines(1)
        meta.append(title_lbl)

        sub_parts: list[str] = []
        if item.subscriptions > 0:
            sub_parts.append(f"{format_count(item.subscriptions)} subs")
        elif item.author:
            sub_parts.append(item.author)
        if item.file_size > 0:
            sub_parts.append(format_file_size(item.file_size))
        sub_lbl = Gtk.Label(label=" · ".join(sub_parts) or item.id)
        sub_lbl.add_css_class("card-subtitle")
        sub_lbl.set_xalign(0)
        sub_lbl.set_ellipsize(Pango.EllipsizeMode.END)
        sub_lbl.set_max_width_chars(22)
        meta.append(sub_lbl)

        self.append(meta)

        self.set_installed(is_installed)
        self.connect("destroy", self._on_destroy)
        self._load_thumbnail_async()

    def _build_tooltip(self) -> str:
        lines = [self.item.title]
        if self.item.author:
            lines.append(f"by {self.item.author}")
        lines.append(f"ID {self.item.id}")
        return "\n".join(lines)

    def _on_destroy(self, *_args: object) -> None:
        self._destroyed = True

    def set_installed(self, installed: bool) -> None:
        self._installed_chip.set_visible(installed)
        if installed:
            self.add_css_class("active")
        else:
            self.remove_css_class("active")

    def _load_thumbnail_async(self) -> None:
        url = self.item.preview_url
        if not url or _WS_SHUTDOWN.is_set():
            return

        def worker() -> None:
            if self._destroyed or _WS_SHUTDOWN.is_set():
                return
            data = fetch_thumbnail_bytes(url)
            if not data or self._destroyed or _WS_SHUTDOWN.is_set():
                return
            pixbuf = _decode_pixbuf_from_bytes(data)
            if pixbuf is not None and not self._destroyed and not _WS_SHUTDOWN.is_set():
                GLib.idle_add(self._apply_pixbuf, pixbuf)

        try:
            _WS_EXECUTOR.submit(worker)
        except RuntimeError:
            return

    def _apply_pixbuf(self, pixbuf: GdkPixbuf.Pixbuf) -> bool:
        if not self._destroyed and not _WS_SHUTDOWN.is_set():
            self._paintable.set_texture(Gdk.Texture.new_for_pixbuf(pixbuf))
            self._preview_stack.set_visible_child_name("image")
        return False


class WorkshopView(Gtk.Box):
    """Browse, search, preview, and subscribe to Steam Workshop wallpapers in-app."""

    def __init__(
        self,
        *,
        on_apply_installed: Callable[[str], None],
        on_toast: Callable[[str], None],
        on_delete_installed: Callable[[str], None] | None = None,
        target_monitor: str = "DP-1",
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self._on_apply_installed = on_apply_installed
        self._on_toast = on_toast
        self._on_delete_installed = on_delete_installed
        self._target_monitor = target_monitor
        self._installed_ids: set[str] = set()

        self._loaded_once = False
        self._fetch_seq = 0
        self._search_debounce_id = 0
        self._query = ""
        self._sort = "trend"
        self._rating = "Everyone"
        self._category = "All"
        self._page = 1
        self._has_next = False
        self._items: list[WorkshopItem] = []
        self._cards_by_id: dict[str, WorkshopCard] = {}
        self._selected_item: WorkshopItem | None = None
        self._inspector_item_id: str | None = None
        self._category_buttons: dict[str, Gtk.ToggleButton] = {}

        self._build_ui()

    def _build_ui(self) -> None:
        # Row 1: Search, sort, rating, open in Steam
        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        bar.add_css_class("toolbar-strip")

        self._search_entry = Gtk.SearchEntry()
        self._search_entry.set_placeholder_text("Search Workshop, paste ID or URL…")
        self._search_entry.set_hexpand(True)
        self._search_entry.connect("search-changed", self._on_search_changed)
        self._search_entry.connect("activate", lambda *_: self._trigger_fetch(reset_page=True))
        bar.append(self._search_entry)

        self._sort_dd = Gtk.DropDown.new_from_strings([lbl for _, lbl in WORKSHOP_SORT_OPTIONS])
        self._sort_dd.add_css_class("sort-dropdown")
        self._sort_dd.set_tooltip_text("Sort Workshop results")
        self._sort_dd.connect("notify::selected", self._on_sort_changed)
        bar.append(self._sort_dd)

        self._rating_dd = Gtk.DropDown.new_from_strings([lbl for _, lbl in WORKSHOP_RATING_OPTIONS])
        self._rating_dd.add_css_class("sort-dropdown")
        self._rating_dd.set_tooltip_text("Content rating filter")
        self._rating_dd.connect("notify::selected", self._on_rating_changed)
        bar.append(self._rating_dd)

        open_steam_btn = Gtk.Button(icon_name="web-browser-symbolic")
        open_steam_btn.add_css_class("flat")
        open_steam_btn.set_tooltip_text("Open Steam Workshop in Steam")
        open_steam_btn.connect("clicked", lambda *_: open_steam_workshop())
        bar.append(open_steam_btn)

        self.append(bar)

        # Row 2: Category pills
        cat_scroll = Gtk.ScrolledWindow()
        cat_scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.NEVER)
        cat_scroll.add_css_class("workshop-cat-strip")
        cat_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        cat_bar.add_css_class("segmented-control")
        cat_bar.set_halign(Gtk.Align.START)

        first_cat: Gtk.ToggleButton | None = None
        for tag in WORKSHOP_CATEGORY_TAGS:
            btn = Gtk.ToggleButton(label=tag)
            btn.add_css_class("segmented-btn")
            if first_cat is None:
                btn.set_active(True)
                first_cat = btn
            else:
                btn.set_group(first_cat)
            btn.connect("toggled", self._on_category_toggled, tag)
            self._category_buttons[tag] = btn
            cat_bar.append(btn)
        cat_scroll.set_child(cat_bar)
        self.append(cat_scroll)

        # Main split view with right detail inspector
        self._split_view = Adw.OverlaySplitView()
        self._split_view.set_sidebar_position(Gtk.PackType.END)
        self._split_view.set_pin_sidebar(True)
        self._split_view.set_min_sidebar_width(284)
        self._split_view.set_max_sidebar_width(308)
        self._split_view.set_show_sidebar(False)
        self._split_view.set_vexpand(True)

        self._stack = Gtk.Stack()
        self._stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self._stack.set_transition_duration(140)

        # Loading page
        loading_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        loading_box.set_valign(Gtk.Align.CENTER)
        loading_box.set_halign(Gtk.Align.CENTER)
        self._spinner = Gtk.Spinner()
        self._spinner.set_size_request(28, 28)
        loading_box.append(self._spinner)
        loading_lbl = Gtk.Label(label="Loading Steam Workshop…")
        loading_lbl.add_css_class("status-summary")
        loading_box.append(loading_lbl)
        self._stack.add_named(loading_box, "loading")

        # Gallery + pagination
        gallery_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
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
        self._flowbox.connect("child-activated", self._on_card_activated)
        scrolled.set_child(self._flowbox)
        gallery_box.append(scrolled)

        pager = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        pager.add_css_class("workshop-pagination")
        pager.set_halign(Gtk.Align.CENTER)
        self._prev_btn = Gtk.Button(label="Previous")
        self._prev_btn.add_css_class("action-btn")
        self._prev_btn.connect("clicked", self._on_prev_page)
        pager.append(self._prev_btn)
        self._page_label = Gtk.Label(label="Page 1")
        self._page_label.add_css_class("status-summary")
        pager.append(self._page_label)
        self._next_btn = Gtk.Button(label="Next")
        self._next_btn.add_css_class("action-btn")
        self._next_btn.connect("clicked", self._on_next_page)
        pager.append(self._next_btn)
        gallery_box.append(pager)
        self._stack.add_named(gallery_box, "gallery")

        # Empty page
        empty_page = Adw.StatusPage()
        empty_page.set_icon_name("system-search-symbolic")
        empty_page.set_title("No Workshop items found")
        empty_page.set_description("Try a different search, category, or paste a Steam Workshop ID.")
        self._stack.add_named(empty_page, "empty")

        # Error page
        self._error_page = Adw.StatusPage()
        self._error_page.set_icon_name("network-offline-symbolic")
        self._error_page.set_title("Could not reach Steam Workshop")
        self._error_page.set_description("Check your internet connection or open the Workshop in Steam.")
        err_actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        err_actions.set_halign(Gtk.Align.CENTER)
        retry_btn = Gtk.Button(label="Retry")
        retry_btn.add_css_class("suggested-action")
        retry_btn.connect("clicked", lambda *_: self._trigger_fetch(reset_page=False))
        err_actions.append(retry_btn)
        steam_btn = Gtk.Button(label="Open in Steam")
        steam_btn.connect("clicked", lambda *_: open_steam_workshop())
        err_actions.append(steam_btn)
        self._error_page.set_child(err_actions)
        self._stack.add_named(self._error_page, "error")

        self._split_view.set_content(self._stack)
        self._split_view.set_sidebar(self._build_inspector())
        self.append(self._split_view)

    def _build_inspector(self) -> Gtk.Widget:
        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scrolled.add_css_class("inspector-sidebar")

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        root.add_css_class("inspector-content")

        self._insp_overlay = Gtk.Overlay()
        self._insp_overlay.add_css_class("inspector-preview")
        self._insp_overlay.set_size_request(252, 142)
        self._insp_overlay.set_overflow(Gtk.Overflow.HIDDEN)

        self._insp_picture = Gtk.Picture()
        self._insp_picture.set_size_request(252, 142)
        self._insp_picture.set_content_fit(Gtk.ContentFit.FILL)
        self._insp_picture.set_can_shrink(True)
        self._insp_paintable = CoverThumbnailPaintable(252, 142)
        self._insp_picture.set_paintable(self._insp_paintable)
        self._insp_overlay.set_child(self._insp_picture)

        self._insp_installed_chip = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self._insp_installed_chip.add_css_class("active-chip")
        self._insp_installed_chip.set_halign(Gtk.Align.START)
        self._insp_installed_chip.set_valign(Gtk.Align.START)
        dot = Gtk.Box()
        dot.add_css_class("live-dot")
        dot.set_valign(Gtk.Align.CENTER)
        self._insp_installed_chip.append(dot)
        lbl = Gtk.Label(label="Installed")
        lbl.add_css_class("active-chip-label")
        self._insp_installed_chip.append(lbl)
        self._insp_overlay.add_overlay(self._insp_installed_chip)
        root.append(self._insp_overlay)

        self._insp_title = Gtk.Label(label="Select a wallpaper")
        self._insp_title.add_css_class("inspector-title")
        self._insp_title.set_xalign(0)
        self._insp_title.set_wrap(True)
        self._insp_title.set_lines(2)
        self._insp_title.set_ellipsize(Pango.EllipsizeMode.END)
        root.append(self._insp_title)

        self._insp_meta = Gtk.Label(label="")
        self._insp_meta.add_css_class("inspector-meta")
        self._insp_meta.set_xalign(0)
        self._insp_meta.set_wrap(True)
        root.append(self._insp_meta)

        self._insp_tags = Gtk.FlowBox()
        self._insp_tags.set_selection_mode(Gtk.SelectionMode.NONE)
        self._insp_tags.set_column_spacing(4)
        self._insp_tags.set_row_spacing(4)
        root.append(self._insp_tags)

        # Primary action
        self._insp_primary_btn = Gtk.Button(label="Subscribe in Steam")
        self._insp_primary_btn.add_css_class("suggested-action")
        self._insp_primary_btn.add_css_class("action-btn")
        self._insp_primary_btn.connect("clicked", self._on_primary_action)
        root.append(self._insp_primary_btn)

        self._insp_delete_btn = Gtk.Button(label="Delete wallpaper")
        self._insp_delete_btn.add_css_class("destructive-action")
        self._insp_delete_btn.add_css_class("action-btn")
        self._insp_delete_btn.connect("clicked", self._on_delete_action)
        self._insp_delete_btn.set_visible(False)
        root.append(self._insp_delete_btn)

        self._insp_hint = Gtk.Label(
            label="Subscribing in Steam downloads it into your Library"
        )
        self._insp_hint.add_css_class("settings-hint")
        self._insp_hint.set_xalign(0)
        self._insp_hint.set_wrap(True)
        root.append(self._insp_hint)

        sec_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        browser_btn = Gtk.Button(label="Open in browser")
        browser_btn.add_css_class("flat")
        browser_btn.add_css_class("action-btn")
        browser_btn.connect("clicked", self._on_open_in_browser)
        sec_row.append(browser_btn)

        copy_id_btn = Gtk.Button(label="Copy ID")
        copy_id_btn.add_css_class("flat")
        copy_id_btn.add_css_class("action-btn")
        copy_id_btn.connect("clicked", self._on_copy_id)
        sec_row.append(copy_id_btn)
        root.append(sec_row)

        self._insp_desc = Gtk.Label(label="")
        self._insp_desc.add_css_class("workshop-desc")
        self._insp_desc.set_xalign(0)
        self._insp_desc.set_wrap(True)
        self._insp_desc.set_selectable(True)
        root.append(self._insp_desc)

        scrolled.set_child(root)
        return scrolled

    def ensure_loaded(self) -> None:
        """Load the initial Workshop page lazily on first visit."""
        if not self._loaded_once:
            self._loaded_once = True
            self._trigger_fetch(reset_page=True)

    def set_installed_ids(self, ids: set[str]) -> None:
        """Update Installed badges live when local Workshop downloads finish."""
        self._installed_ids = set(ids)
        for wid, card in self._cards_by_id.items():
            card.set_installed(wid in self._installed_ids)
        if self._selected_item is not None:
            self._sync_inspector_action(self._selected_item)

    def set_target_monitor(self, monitor: str) -> None:
        self._target_monitor = monitor
        if self._selected_item is not None:
            self._sync_inspector_action(self._selected_item)

    def _on_search_changed(self, entry: Gtk.SearchEntry) -> None:
        self._query = entry.get_text()
        if self._search_debounce_id:
            GLib.source_remove(self._search_debounce_id)
        self._search_debounce_id = GLib.timeout_add(450, self._flush_search)

    def _flush_search(self) -> bool:
        self._search_debounce_id = 0
        self._trigger_fetch(reset_page=True)
        return False

    def _on_sort_changed(self, dd: Gtk.DropDown, _pspec: object) -> None:
        idx = dd.get_selected()
        if 0 <= idx < len(WORKSHOP_SORT_OPTIONS):
            self._sort = WORKSHOP_SORT_OPTIONS[idx][0]
            if self._loaded_once:
                self._trigger_fetch(reset_page=True)

    def _on_rating_changed(self, dd: Gtk.DropDown, _pspec: object) -> None:
        idx = dd.get_selected()
        if 0 <= idx < len(WORKSHOP_RATING_OPTIONS):
            self._rating = WORKSHOP_RATING_OPTIONS[idx][0]
            if self._loaded_once:
                self._trigger_fetch(reset_page=True)

    def _on_category_toggled(self, btn: Gtk.ToggleButton, tag: str) -> None:
        if not btn.get_active() or self._category == tag:
            return
        self._category = tag
        if self._loaded_once:
            self._trigger_fetch(reset_page=True)

    def _on_prev_page(self, *_args: object) -> None:
        if self._page > 1:
            self._page -= 1
            self._trigger_fetch(reset_page=False)

    def _on_next_page(self, *_args: object) -> None:
        if self._has_next:
            self._page += 1
            self._trigger_fetch(reset_page=False)

    def _trigger_fetch(self, *, reset_page: bool) -> None:
        if reset_page:
            self._page = 1
        self._fetch_seq += 1
        seq = self._fetch_seq
        query = self._query
        sort = self._sort
        page = self._page
        category = self._category
        rating = self._rating

        self._spinner.start()
        self._stack.set_visible_child_name("loading")

        def worker() -> None:
            try:
                items, has_next = browse_workshop(
                    query=query,
                    sort=sort,
                    page=page,
                    category=category,
                    rating=rating,
                )
            except Exception as exc:
                GLib.idle_add(self._on_fetch_error, seq, str(exc))
                return
            GLib.idle_add(self._on_fetch_done, seq, items, has_next)

        threading.Thread(target=worker, daemon=True).start()

    def _on_fetch_error(self, seq: int, message: str) -> bool:
        if seq != self._fetch_seq:
            return False
        self._spinner.stop()
        self._error_page.set_description(
            f"Could not load Steam Workshop ({message}). You can retry or open Steam directly."
        )
        self._stack.set_visible_child_name("error")
        return False

    def _on_fetch_done(
        self, seq: int, items: list[WorkshopItem], has_next: bool
    ) -> bool:
        if seq != self._fetch_seq:
            return False
        self._spinner.stop()
        self._items = items
        self._has_next = has_next
        self._prev_btn.set_sensitive(self._page > 1)
        self._next_btn.set_sensitive(has_next)
        self._page_label.set_label(f"Page {self._page}")

        while (child := self._flowbox.get_first_child()) is not None:
            self._flowbox.remove(child)
        self._cards_by_id.clear()

        if not items:
            self._stack.set_visible_child_name("empty")
            return False

        for item in items:
            card = WorkshopCard(item, is_installed=(item.id in self._installed_ids))
            self._cards_by_id[item.id] = card
            self._flowbox.append(card)
        self._stack.set_visible_child_name("gallery")
        return False

    def _on_card_activated(self, _fb: Gtk.FlowBox, child: Gtk.FlowBoxChild) -> None:
        card = child.get_child()
        if not isinstance(card, WorkshopCard):
            return
        self._select_item(card.item)

    def _select_item(self, item: WorkshopItem) -> None:
        self._selected_item = item
        self._inspector_item_id = item.id
        self._split_view.set_show_sidebar(True)

        self._insp_title.set_label(item.title)
        meta_parts: list[str] = []
        if item.author:
            meta_parts.append(f"by {item.author}")
        meta_parts.append(f"ID {item.id}")
        if item.subscriptions > 0:
            meta_parts.append(f"{format_count(item.subscriptions)} subs")
        if item.file_size > 0:
            meta_parts.append(format_file_size(item.file_size))
        self._insp_meta.set_label(" · ".join(meta_parts))

        while (child := self._insp_tags.get_first_child()) is not None:
            self._insp_tags.remove(child)
        for tag in item.tags[:8]:
            lbl = Gtk.Label(label=tag)
            lbl.add_css_class("inspector-tag")
            self._insp_tags.append(lbl)

        self._insp_desc.set_label(item.description[:1200] if item.description else "No description.")
        self._sync_inspector_action(item)

        self._insp_paintable.set_texture(None)
        if item.preview_url:
            url = item.preview_url
            wid = item.id

            def worker() -> None:
                data = fetch_thumbnail_bytes(url)
                if not data or _WS_SHUTDOWN.is_set():
                    return
                pb = _decode_pixbuf_from_bytes(data)
                if pb is not None and not _WS_SHUTDOWN.is_set():
                    GLib.idle_add(self._apply_inspector_pixbuf, wid, pb)

            try:
                _WS_EXECUTOR.submit(worker)
            except RuntimeError:
                pass

    def _apply_inspector_pixbuf(self, wid: str, pixbuf: GdkPixbuf.Pixbuf) -> bool:
        if self._inspector_item_id == wid and not _WS_SHUTDOWN.is_set():
            self._insp_paintable.set_texture(Gdk.Texture.new_for_pixbuf(pixbuf))
        return False

    def _sync_inspector_action(self, item: WorkshopItem) -> None:
        installed = item.id in self._installed_ids
        self._insp_installed_chip.set_visible(installed)
        self._insp_hint.set_visible(not installed)
        self._insp_delete_btn.set_visible(
            installed and self._on_delete_installed is not None
        )
        if installed:
            self._insp_primary_btn.set_label(f"Apply to {self._target_monitor}")
        else:
            self._insp_primary_btn.set_label("Subscribe in Steam")

    def _on_delete_action(self, *_args: object) -> None:
        item = self._selected_item
        if item is None or self._on_delete_installed is None:
            return
        if item.id in self._installed_ids:
            self._on_delete_installed(item.id)

    def _on_primary_action(self, *_args: object) -> None:
        item = self._selected_item
        if item is None:
            return
        if item.id in self._installed_ids:
            self._on_apply_installed(item.id)
        else:
            if not open_steam_workshop(item.id):
                self._on_toast("Could not open Steam Workshop")

    def _on_open_in_browser(self, *_args: object) -> None:
        item = self._selected_item
        if item is None:
            return
        url = f"https://steamcommunity.com/sharedfiles/filedetails/?id={item.id}"
        try:
            Gio.AppInfo.launch_default_for_uri(url, None)
        except Exception:
            self._on_toast("Could not open browser")

    def _on_copy_id(self, *_args: object) -> None:
        item = self._selected_item
        if item is None:
            return
        display = Gdk.Display.get_default()
        if display is not None:
            display.get_clipboard().set(item.id)
            self._on_toast(f"Copied ID {item.id}")
