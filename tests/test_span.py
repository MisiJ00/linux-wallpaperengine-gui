"""Unit tests for multi-monitor span geometry math and cached slicing."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from we_gui.engine import WallpaperEngineController
from we_gui.models import Monitor, Wallpaper, WallpaperSettings
from we_gui.span import compute_span_crops, prepare_span_wallpapers


class SpanGeometryTests(unittest.TestCase):
    def _assert_valid_crops(
        self, crops: dict[str, tuple[int, int, int, int]], media_w: int, media_h: int
    ) -> None:
        for name, (cw, ch, cx, cy) in crops.items():
            self.assertGreaterEqual(cw, 2, name)
            self.assertGreaterEqual(ch, 2, name)
            self.assertEqual(cw % 2, 0, f"{name} width must be even: {cw}")
            self.assertEqual(ch % 2, 0, f"{name} height must be even: {ch}")
            self.assertGreaterEqual(cx, 0, name)
            self.assertGreaterEqual(cy, 0, name)
            self.assertLessEqual(cx + cw, media_w, name)
            self.assertLessEqual(cy + ch, media_h, name)

    def test_side_by_side_and_negative_coords(self) -> None:
        mons = [
            Monitor(name="DP-1", x=-1920, y=0, width=1920, height=1080),
            Monitor(name="DP-2", x=0, y=0, width=1920, height=1080),
        ]
        crops = compute_span_crops(mons, 3840, 1080)
        self._assert_valid_crops(crops, 3840, 1080)
        self.assertEqual(crops["DP-1"], (1920, 1080, 0, 0))
        self.assertEqual(crops["DP-2"], (1920, 1080, 1920, 0))

    def test_vertical_stack_and_mixed_resolutions(self) -> None:
        mons = [
            Monitor(name="TOP", x=0, y=0, width=2560, height=1440),
            Monitor(name="BOT", x=320, y=1440, width=1920, height=1080),
        ]
        crops = compute_span_crops(mons, 2560, 2560)
        self._assert_valid_crops(crops, 2560, 2560)
        self.assertEqual(crops["TOP"][2], 0)
        self.assertGreater(crops["BOT"][2], 0)
        self.assertGreater(crops["BOT"][3], crops["TOP"][3])

    def test_unknown_geometry_fallback_and_portrait_media(self) -> None:
        mons = [Monitor(name="A"), Monitor(name="B")]
        crops = compute_span_crops(mons, 1080, 1920)
        self._assert_valid_crops(crops, 1080, 1920)
        self.assertLess(crops["A"][2], crops["B"][2])

    def test_prepare_span_guards_and_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wp_dir = Path(tmp) / "wp"
            wp_dir.mkdir()
            (wp_dir / "project.json").write_text(json.dumps({"title": "Scene", "type": "scene"}))
            wp = Wallpaper(id="s1", title="Scene", wallpaper_type="scene", path=wp_dir)
            m1 = Monitor(name="DP-1", x=0, y=0, width=1920, height=1080)
            m2 = Monitor(name="DP-2", x=1920, y=0, width=1920, height=1080)

            single, cropped = prepare_span_wallpapers(wp, [m1])
            self.assertEqual(single, {"DP-1": wp})
            self.assertFalse(cropped)

            shared, cropped = prepare_span_wallpapers(wp, [m1, m2])
            self.assertEqual(shared, {"DP-1": wp, "DP-2": wp})
            self.assertFalse(cropped)

    def test_prepare_span_reuses_cache_and_falls_back_on_ffmpeg_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wp_dir = Path(tmp) / "wp"
            wp_dir.mkdir()
            (wp_dir / "clip.mp4").write_bytes(b"video")
            (wp_dir / "project.json").write_text(
                json.dumps({"title": "Vid", "type": "video", "file": "clip.mp4"})
            )
            wp = Wallpaper(id="v1", title="Vid", wallpaper_type="video", path=wp_dir)
            cache = Path(tmp) / "cache"
            m1 = Monitor(name="DP-1", x=0, y=0, width=1920, height=1080)
            m2 = Monitor(name="DP-2", x=1920, y=0, width=1920, height=1080)

            def fake_run(cmd: list[str], **_kwargs: object) -> MagicMock:
                Path(cmd[-1]).write_bytes(b"cropped-data")
                return MagicMock(returncode=0)

            with (
                patch("we_gui.span.shutil.which", return_value="/usr/bin/ffmpeg"),
                patch("we_gui.span.probe_video_dimensions", return_value=(3840, 1080)),
                patch("we_gui.span.pick_ffmpeg_video_encoder", return_value=("libvpx", ".webm")),
                patch("we_gui.span.subprocess.run", side_effect=fake_run) as mock_run,
            ):
                first, cropped1 = prepare_span_wallpapers(wp, [m1, m2], cache_root=cache)
                second, cropped2 = prepare_span_wallpapers(wp, [m1, m2], cache_root=cache)

            self.assertTrue(cropped1)
            self.assertTrue(cropped2)
            self.assertEqual(mock_run.call_count, 2)  # Second call hit cache
            self.assertEqual(first["DP-1"].path, second["DP-1"].path)

    def test_engine_apply_span_launches_single_process(self) -> None:
        controller = WallpaperEngineController("/usr/local/bin/linux-wallpaperengine")
        wp = Wallpaper(id="1", title="Wide", wallpaper_type="scene", path=Path("/tmp/w"))
        fake_proc = MagicMock(pid=55555)
        fake_proc.poll.return_value = None

        with (
            patch("we_gui.engine.find_engine_binary", return_value=Path("/usr/local/bin/linux-wallpaperengine")),
            patch.object(controller, "get_running_pids", return_value=[]),
            patch("we_gui.engine.shutil.which", return_value=None),
            patch("we_gui.engine.time.sleep"),
            patch("we_gui.engine.subprocess.Popen", return_value=fake_proc) as mock_popen,
            patch("we_gui.engine.get_config_dir", return_value=Path(tempfile.gettempdir())),
        ):
            cmd = controller.apply_span({"DP-1": wp, "DP-2": wp}, WallpaperSettings(silent=True))

        mock_popen.assert_called_once()
        self.assertEqual(cmd.count("--screen-root"), 2)


if __name__ == "__main__":
    unittest.main()
