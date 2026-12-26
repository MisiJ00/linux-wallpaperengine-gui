"""Unit tests for fixed-size cover thumbnail paintable (hover flicker fix)."""

from __future__ import annotations

import unittest

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("GdkPixbuf", "2.0")

from gi.repository import Gdk, GdkPixbuf  # noqa: E402

from we_gui.ui.wallpaper_card import CARD_WIDTH, PREVIEW_HEIGHT, CoverThumbnailPaintable  # noqa: E402


class CoverThumbnailPaintableTests(unittest.TestCase):
    def test_constant_intrinsic_size_and_no_invalidate_size_signal(self) -> None:
        paintable = CoverThumbnailPaintable(CARD_WIDTH, PREVIEW_HEIGHT)
        self.assertEqual(paintable.get_flags(), Gdk.PaintableFlags.SIZE)
        self.assertEqual(paintable.get_intrinsic_width(), CARD_WIDTH)
        self.assertEqual(paintable.get_intrinsic_height(), PREVIEW_HEIGHT)
        self.assertAlmostEqual(
            paintable.get_intrinsic_aspect_ratio(), CARD_WIDTH / PREVIEW_HEIGHT, places=4
        )

        contents_hits: list[int] = []
        size_hits: list[int] = []
        paintable.connect("invalidate-contents", lambda *_: contents_hits.append(1))
        paintable.connect("invalidate-size", lambda *_: size_hits.append(1))

        # Square, ultrawide, and portrait textures must never invalidate intrinsic size.
        for w, h in ((400, 400), (3840, 1080), (1080, 1920)):
            pb = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, w, h)
            tex = Gdk.Texture.new_for_pixbuf(pb)
            paintable.set_texture(tex)
            self.assertEqual(paintable.get_intrinsic_width(), CARD_WIDTH)
            self.assertEqual(paintable.get_intrinsic_height(), PREVIEW_HEIGHT)

        paintable.set_texture(None)
        self.assertEqual(len(contents_hits), 4)
        self.assertEqual(len(size_hits), 0)


if __name__ == "__main__":
    unittest.main()
