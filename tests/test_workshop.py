"""Unit tests for the in-app Steam Workshop browser client and HTML parser."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from we_gui.workshop import (
    WorkshopItem,
    browse_workshop,
    build_browse_url,
    extract_workshop_id,
    fetch_item_details,
    fetch_thumbnail_bytes,
    format_count,
    format_file_size,
    parse_browse_html,
    strip_bbcode,
)

SAMPLE_BROWSE_HTML = """
<div class="workshopBrowseItems">
  <div class="workshopItem">
    <a href="https://steamcommunity.com/sharedfiles/filedetails/?id=2849102345&amp;searchtext=rain" data-publishedfileid="2849102345" class="ugc">
      <div class="workshopItemPreviewHolder aspectratio_16x9">
        <img class="workshopItemPreviewImage aspectratio_16x9" src="https://images.steamusercontent.com/ugc/123/preview.jpg">
      </div>
    </a>
    <a href="https://steamcommunity.com/sharedfiles/filedetails/?id=2849102345">
      <div class="workshopItemTitle ellipsis">Cyberpunk Rain &amp; Neon</div>
    </a>
    <div class="workshopItemAuthorName ellipsis">by <a href="https://steamcommunity.com/id/artist/">NeoArtist</a></div>
  </div>
  <div class="workshopItem">
    <a href="https://steamcommunity.com/sharedfiles/filedetails/?id=3000111222" class="ugc">
      <img class="workshopItemPreviewImage" src="https://images.steamusercontent.com/ugc/456/p2.png">
    </a>
    <div class="workshopItemTitle">Quiet Forest</div>
    <div class="workshopItemAuthorName">by Woodland</div>
  </div>
</div>
<div class="workshopBrowsePagingControls">
  <a class="pagebtn disabled">&lt;</a>
  <a class="pagebtn" href="https://steamcommunity.com/workshop/browse/?appid=431960&amp;p=2">&gt;</a>
</div>
"""


class WorkshopClientTests(unittest.TestCase):
    def test_extract_workshop_id(self) -> None:
        self.assertEqual(extract_workshop_id("2849102345"), "2849102345")
        self.assertEqual(
            extract_workshop_id("https://steamcommunity.com/sharedfiles/filedetails/?id=2849102345"),
            "2849102345",
        )
        self.assertEqual(
            extract_workshop_id("steam://url/CommunityFilePage/3000111222"),
            "3000111222",
        )
        self.assertIsNone(extract_workshop_id("cyberpunk rain"))
        self.assertIsNone(extract_workshop_id("42"))

    def test_formatting_and_bbcode_stripping(self) -> None:
        raw = "[h1]Hello[/h1]\n[b]Bold[/b] [img]http://x/y.png[/img]\n[list][*]One\n[*]Two[/list]\n\n\n\nEnd"
        cleaned = strip_bbcode(raw)
        self.assertNotIn("[h1]", cleaned)
        self.assertNotIn("[img]", cleaned)
        self.assertIn("• One", cleaned)
        self.assertNotIn("\n\n\n", cleaned)

        self.assertEqual(format_file_size(0), "")
        self.assertEqual(format_file_size(512 * 1024), "512 KB")
        self.assertEqual(format_file_size(int(42.5 * 1024 * 1024)), "42.5 MB")
        self.assertEqual(format_file_size(int(1.2 * 1024**3)), "1.2 GB")
        self.assertEqual(format_count(812), "812")
        self.assertEqual(format_count(45200), "45.2k")
        self.assertEqual(format_count(1300000), "1.3M")

    def test_build_browse_url(self) -> None:
        url = build_browse_url(query="neon city", sort="toprated", page=2, category="Cyberpunk", rating="Everyone")
        self.assertIn("appid=431960", url)
        self.assertIn("browsesort=toprated", url)
        self.assertIn("days=-1", url)
        self.assertIn("p=2", url)
        self.assertIn("searchtext=neon+city", url)
        self.assertIn("requiredtags%5B%5D=Cyberpunk", url)
        self.assertIn("requiredtags%5B%5D=Everyone", url)

        url_4k = build_browse_url(sort="trend", category="4K", rating="Everyone")
        self.assertIn("days=7", url_4k)
        self.assertIn("requiredtags%5B%5D=3840+x+2160", url_4k)
        self.assertNotIn("requiredtags%5B%5D=4K", url_4k)

    def test_parse_ssr_valve_json_and_skip_redundant_enrich(self) -> None:
        inner_data = {
            "queries": [
                {"queryKey": ["apphub", 431960], "state": {"data": {}}},
                {
                    "queryKey": ["workshop_browse", {}],
                    "state": {
                        "data": {
                            "current_page": 1,
                            "total_pages": 5,
                            "results": [
                                {
                                    "publishedfileid": "3859639727",
                                    "title": "Columbina Moon",
                                    "preview_url": "https://images.steamusercontent.com/ugc/1/p.jpg",
                                    "short_description": "[b]4K[/b] scene",
                                    "file_size": "259087120",
                                    "subscriptions": 29544,
                                    "favorited": 1200,
                                    "views": 50000,
                                    "time_updated": 1798147957,
                                    "tags": [{"tag": "Scene"}, {"tag": "3840 x 2160"}],
                                }
                            ],
                        }
                    },
                },
            ]
        }
        # Test both stringified and dict queryData
        for qd_val in (json.dumps(inner_data), inner_data):
            outer = {"renderContext": {"queryData": qd_val}}
            html = f'<html><script type="application/json" id="valve-ssr-data">{json.dumps(outer)}</script></html>'
            items, has_next = parse_browse_html(html, current_page=1)
            self.assertTrue(has_next)
            self.assertEqual(len(items), 1)
            it = items[0]
            self.assertEqual(it.id, "3859639727")
            self.assertEqual(it.title, "Columbina Moon")
            self.assertEqual(it.wallpaper_type, "scene")
            self.assertEqual(it.description, "4K scene")
            self.assertEqual(it.file_size, 259087120)
            self.assertEqual(it.subscriptions, 29544)
            self.assertIn("3840 x 2160", it.tags)

        # browse_workshop skips redundant fetch_item_details for already-enriched SSR items
        outer_last = {
            "renderContext": {
                "queryData": {
                    "queries": [
                        {
                            "state": {
                                "data": {
                                    "current_page": 5,
                                    "total_pages": 5,
                                    "results": inner_data["queries"][1]["state"]["data"]["results"],
                                }
                            }
                        }
                    ]
                }
            }
        }
        ssr_html = f'<script id="valve-ssr-data">{json.dumps(outer_last)}</script>'
        fake_resp = MagicMock()
        fake_resp.__enter__.return_value.read.return_value = ssr_html.encode("utf-8")
        with (
            patch("we_gui.workshop.urlopen", return_value=fake_resp),
            patch("we_gui.workshop.fetch_item_details") as mock_det,
        ):
            items, has_next = browse_workshop("moon", enrich=True)
        self.assertEqual(len(items), 1)
        self.assertFalse(has_next)
        mock_det.assert_not_called()

    def test_tertiary_link_id_fallback(self) -> None:
        html = '<a href="https://steamcommunity.com/sharedfiles/filedetails/?id=3859639727">x</a>'
        fake_resp = MagicMock()
        fake_resp.__enter__.return_value.read.return_value = html.encode("utf-8")
        fallback_item = WorkshopItem(id="3859639727", title="Fallback Item", wallpaper_type="scene")
        with (
            patch("we_gui.workshop.urlopen", return_value=fake_resp),
            patch("we_gui.workshop.fetch_item_details", return_value={"3859639727": fallback_item}),
        ):
            items, has_next = browse_workshop("test")
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].title, "Fallback Item")
        self.assertFalse(has_next)

    def test_parse_browse_html(self) -> None:
        items, has_next = parse_browse_html(SAMPLE_BROWSE_HTML, current_page=1)
        self.assertTrue(has_next)
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0].id, "2849102345")
        self.assertEqual(items[0].title, "Cyberpunk Rain & Neon")
        self.assertEqual(items[0].author, "NeoArtist")
        self.assertTrue(items[0].preview_url.startswith("https://"))
        self.assertEqual(items[1].id, "3000111222")
        self.assertEqual(items[1].author, "Woodland")

    def test_fetch_item_details_and_browse_enrichment(self) -> None:
        api_payload = {
            "response": {
                "publishedfiledetails": [
                    {
                        "publishedfileid": "2849102345",
                        "result": 1,
                        "title": "Cyberpunk Rain & Neon",
                        "description": "[b]Rainy[/b] neon city",
                        "preview_url": "https://images.steamusercontent.com/ugc/123/preview.jpg",
                        "file_size": 10485760,
                        "subscriptions": 45200,
                        "favorited": 3100,
                        "views": 90000,
                        "tags": [{"tag": "Scene"}, {"tag": "Cyberpunk"}],
                    }
                ]
            }
        }
        fake_resp = MagicMock()
        fake_resp.__enter__.return_value.read.return_value = json.dumps(api_payload).encode("utf-8")
        with patch("we_gui.workshop.urlopen", return_value=fake_resp):
            details = fetch_item_details(["2849102345"])
        self.assertEqual(details["2849102345"].wallpaper_type, "scene")
        self.assertEqual(details["2849102345"].description, "Rainy neon city")
        self.assertEqual(details["2849102345"].subscriptions, 45200)

        # Direct ID lookup skips HTML scraping
        with patch("we_gui.workshop.fetch_item_details", return_value=details):
            items, has_next = browse_workshop("2849102345")
        self.assertEqual(len(items), 1)
        self.assertFalse(has_next)

        # Graceful fallback when enrichment API fails
        fake_html = MagicMock()
        fake_html.__enter__.return_value.read.return_value = SAMPLE_BROWSE_HTML.encode("utf-8")
        with (
            patch("we_gui.workshop.urlopen", return_value=fake_html),
            patch("we_gui.workshop.fetch_item_details", side_effect=RuntimeError("api down")),
        ):
            items, has_next = browse_workshop("rain", enrich=True)
        self.assertEqual(len(items), 2)
        self.assertTrue(has_next)

    def test_fetch_thumbnail_bytes_https_only_and_cache(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp)
            self.assertIsNone(fetch_thumbnail_bytes("http://insecure.example/a.jpg", cache_dir=cache))

            fake_resp = MagicMock()
            fake_resp.__enter__.return_value.read.return_value = b"JPEGDATA"
            with patch("we_gui.workshop.urlopen", return_value=fake_resp) as mock_open:
                data1 = fetch_thumbnail_bytes("https://images.example/a.jpg", cache_dir=cache)
                data2 = fetch_thumbnail_bytes("https://images.example/a.jpg", cache_dir=cache)

            self.assertEqual(data1, b"JPEGDATA")
            self.assertEqual(data2, b"JPEGDATA")
            mock_open.assert_called_once()


if __name__ == "__main__":
    unittest.main()
