"""Pure stdlib Steam Workshop browser client, HTML parser, and metadata enricher."""

from __future__ import annotations

from dataclasses import dataclass, replace
import hashlib
from html import unescape
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
from urllib.parse import parse_qs, urlencode, urlparse
from urllib.request import Request, urlopen

WORKSHOP_APP_ID = "431960"
WORKSHOP_BROWSE_ENDPOINT = "https://steamcommunity.com/workshop/browse/"
WORKSHOP_DETAILS_ENDPOINT = (
    "https://api.steampowered.com/ISteamRemoteStorage/GetPublishedFileDetails/v1/"
)
_USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
)

WORKSHOP_SORT_OPTIONS: tuple[tuple[str, str], ...] = (
    ("trend", "Trending"),
    ("totaluniquesubscribers", "Most subscribed"),
    ("toprated", "Top rated"),
    ("mostrecent", "Most recent"),
)

WORKSHOP_RATING_OPTIONS: tuple[tuple[str, str], ...] = (
    ("Everyone", "Everyone"),
    ("Questionable", "Questionable"),
    ("All", "All ratings"),
)

WORKSHOP_CATEGORY_TAGS: tuple[str, ...] = (
    "All",
    "Scene",
    "Video",
    "Anime",
    "Cyberpunk",
    "Nature",
    "Sci-Fi",
    "Abstract",
    "Relaxing",
    "4K",
)

WORKSHOP_CATEGORY_TAG_MAP: dict[str, str] = {
    "4K": "3840 x 2160",
}

_TYPE_TAGS = ("scene", "video", "web", "application")
_BARE_ID_RE = re.compile(r"^\d{6,12}$")
_URL_ID_RE = re.compile(r"(?:[?&]id=|CommunityFilePage/)(\d{6,12})")
_BBCODE_IMG_RE = re.compile(r"\[img\].*?\[/img\]", re.IGNORECASE | re.DOTALL)
_BBCODE_TAG_RE = re.compile(r"\[/?[a-zA-Z0-9*]+(?:=[^\]]*)?\]")
_EXCESS_NEWLINES_RE = re.compile(r"\n{3,}")
_PAGE_PARAM_RE = re.compile(r"[?&]p=(\d+)")
_SSR_SCRIPT_RE = re.compile(
    r'<script[^>]*\bid=["\']valve-ssr-data["\'][^>]*>(.*?)</script>',
    re.DOTALL | re.IGNORECASE,
)
_FILE_ID_LINK_RE = re.compile(r"sharedfiles/filedetails/\?id=(\d{6,12})")


@dataclass(frozen=True)
class WorkshopItem:
    """Represents a Steam Workshop item returned by browse or details API."""

    id: str
    title: str
    author: str = ""
    preview_url: str = ""
    wallpaper_type: str = ""
    tags: tuple[str, ...] = ()
    description: str = ""
    file_size: int = 0
    subscriptions: int = 0
    favorited: int = 0
    views: int = 0
    time_updated: int = 0

    @property
    def display_type(self) -> str:
        mapping = {
            "scene": "Scene",
            "video": "Video",
            "web": "Web",
            "application": "App",
        }
        return mapping.get(self.wallpaper_type.lower(), "")


def extract_workshop_id(query: str) -> str | None:
    """Extract a Steam Workshop item ID from a bare numeric ID or Steam URL."""
    q = query.strip()
    if not q:
        return None
    if _BARE_ID_RE.match(q):
        return q
    match = _URL_ID_RE.search(q)
    return match.group(1) if match else None


def strip_bbcode(text: str) -> str:
    """Remove Steam BBCode formatting tags and collapse extra blank lines."""
    if not text:
        return ""
    cleaned = _BBCODE_IMG_RE.sub("", text)
    cleaned = cleaned.replace("[*]", "• ")
    cleaned = _BBCODE_TAG_RE.sub("", cleaned)
    cleaned = unescape(cleaned).replace("\r\n", "\n").replace("\r", "\n")
    cleaned = _EXCESS_NEWLINES_RE.sub("\n\n", cleaned)
    return cleaned.strip()


def format_file_size(num_bytes: int) -> str:
    """Format byte size into a compact human-readable string."""
    if num_bytes <= 0:
        return ""
    if num_bytes >= 1024**3:
        return f"{num_bytes / 1024**3:.1f} GB"
    if num_bytes >= 1024**2:
        return f"{num_bytes / 1024**2:.1f} MB"
    if num_bytes >= 1024:
        return f"{round(num_bytes / 1024)} KB"
    return f"{num_bytes} B"


def format_count(count: int) -> str:
    """Format large subscriber/view counts compactly (e.g. 45.2k, 1.3M)."""
    if count <= 0:
        return "0"
    if count >= 1_000_000:
        return f"{count / 1_000_000:.1f}M"
    if count >= 1_000:
        return f"{count / 1_000:.1f}k"
    return str(count)


def build_browse_url(
    query: str = "",
    sort: str = "trend",
    page: int = 1,
    category: str = "All",
    rating: str = "Everyone",
) -> str:
    """Build a Steam Community Workshop browse URL for Wallpaper Engine."""
    sort_val = sort or "trend"
    params: list[tuple[str, str]] = [
        ("appid", WORKSHOP_APP_ID),
        ("browsesort", sort_val),
        ("section", "readytouseitems"),
        ("actualsort", sort_val),
        ("p", str(max(1, int(page)))),
    ]
    if sort_val == "trend":
        params.append(("days", "7"))
    elif sort_val in ("toprated", "totaluniquesubscribers"):
        params.append(("days", "-1"))
    q = query.strip()
    if q:
        params.append(("searchtext", q))
    if category and category != "All":
        mapped_cat = WORKSHOP_CATEGORY_TAG_MAP.get(category, category)
        params.append(("requiredtags[]", mapped_cat))
    if rating and rating != "All":
        params.append(("requiredtags[]", rating))
    return f"{WORKSHOP_BROWSE_ENDPOINT}?{urlencode(params)}"


class _WorkshopBrowseParser(HTMLParser):
    """Lightweight stdlib parser for Steam Workshop browse HTML cards."""

    def __init__(self, current_page: int = 1) -> None:
        super().__init__(convert_charrefs=True)
        self._current_page = max(1, current_page)
        self.items: list[WorkshopItem] = []
        self.has_next: bool = False

        self._in_item = False
        self._item_depth = 0
        self._cur_id = ""
        self._cur_title: list[str] = []
        self._cur_author: list[str] = []
        self._cur_preview = ""
        self._in_title = False
        self._in_author = False
        self._in_pagebtn = False
        self._pagebtn_text: list[str] = []
        self._pagebtn_href = ""

    @staticmethod
    def _attr(attrs: list[tuple[str, str | None]], name: str) -> str:
        for key, val in attrs:
            if key == name and val is not None:
                return val
        return ""

    @staticmethod
    def _classes(attrs: list[tuple[str, str | None]]) -> set[str]:
        return set(_WorkshopBrowseParser._attr(attrs, "class").split())

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        classes = self._classes(attrs)

        if tag == "a" and "pagebtn" in classes and "disabled" not in classes:
            self._in_pagebtn = True
            self._pagebtn_text = []
            self._pagebtn_href = self._attr(attrs, "href")
            return

        if tag == "div" and not self._in_item and "workshopItem" in classes:
            self._in_item = True
            self._item_depth = 1
            self._cur_id = ""
            self._cur_title = []
            self._cur_author = []
            self._cur_preview = ""
            self._in_title = False
            self._in_author = False
            return

        if not self._in_item:
            return

        if tag == "div":
            self._item_depth += 1
            if "workshopItemTitle" in classes:
                self._in_title = True
            elif "workshopItemAuthorName" in classes:
                self._in_author = True
        elif tag == "a":
            published_id = self._attr(attrs, "data-publishedfileid").strip()
            if published_id and not self._cur_id:
                self._cur_id = published_id
            elif not self._cur_id:
                href = self._attr(attrs, "href")
                if href:
                    qs = parse_qs(urlparse(href).query)
                    if "id" in qs and qs["id"]:
                        self._cur_id = qs["id"][0].strip()
            if self._in_author and not self._cur_author:
                pass
        elif tag == "img" and "workshopItemPreviewImage" in classes and not self._cur_preview:
            src = self._attr(attrs, "src").strip()
            if src.startswith("https://") or src.startswith("http://"):
                self._cur_preview = src

    def handle_data(self, data: str) -> None:
        if self._in_pagebtn:
            self._pagebtn_text.append(data)
        if not self._in_item:
            return
        if self._in_title:
            self._cur_title.append(data)
        elif self._in_author:
            self._cur_author.append(data)

    def handle_endtag(self, tag: str) -> None:
        if self._in_pagebtn and tag == "a":
            txt = "".join(self._pagebtn_text).strip()
            if txt in (">", "»"):
                self.has_next = True
            elif self._pagebtn_href:
                m = _PAGE_PARAM_RE.search(self._pagebtn_href)
                if m and int(m.group(1)) > self._current_page:
                    self.has_next = True
            self._in_pagebtn = False
            self._pagebtn_href = ""
            return

        if not self._in_item or tag != "div":
            return

        if self._in_title:
            self._in_title = False
        elif self._in_author:
            self._in_author = False

        self._item_depth -= 1
        if self._item_depth <= 0:
            self._in_item = False
            title = "".join(self._cur_title).strip()
            author = "".join(self._cur_author).strip()
            if author.lower().startswith("by "):
                author = author[3:].strip()
            if self._cur_id:
                self.items.append(
                    WorkshopItem(
                        id=self._cur_id,
                        title=title or self._cur_id,
                        author=author,
                        preview_url=self._cur_preview,
                    )
                )


def _parse_ssr_result_entry(entry: dict[str, object]) -> WorkshopItem | None:
    """Parse a single Steam SSR workshop_browse result or details API entry."""
    wid = str(entry.get("publishedfileid") or "").strip()
    if not wid:
        return None
    raw_tags = entry.get("tags")
    tags: list[str] = []
    if isinstance(raw_tags, list):
        for t in raw_tags:
            if isinstance(t, dict):
                tag_name = str(t.get("tag") or t.get("display_name") or "").strip()
                if tag_name:
                    tags.append(tag_name)
            elif isinstance(t, str) and t.strip():
                tags.append(t.strip())

    def _int(key: str) -> int:
        try:
            return max(0, int(entry.get(key, 0) or 0))
        except (TypeError, ValueError):
            return 0

    desc_raw = entry.get("description") or entry.get("short_description") or ""
    return WorkshopItem(
        id=wid,
        title=str(entry.get("title") or wid).strip(),
        preview_url=str(entry.get("preview_url") or "").strip(),
        wallpaper_type=_infer_type_from_tags(tags),
        tags=tuple(tags),
        description=strip_bbcode(str(desc_raw)),
        file_size=_int("file_size"),
        subscriptions=_int("subscriptions"),
        favorited=_int("favorited"),
        views=_int("views"),
        time_updated=_int("time_updated"),
    )


def _parse_ssr_browse_json(
    html: str, *, current_page: int = 1
) -> tuple[list[WorkshopItem], bool] | None:
    """Extract structured Workshop browse results from Steam's React SSR JSON payload."""
    match = _SSR_SCRIPT_RE.search(html)
    if match is None:
        return None
    try:
        outer = json.loads(match.group(1))
    except Exception:
        return None
    if not isinstance(outer, dict):
        return None
    render_ctx = outer.get("renderContext")
    if not isinstance(render_ctx, dict):
        return None
    query_data = render_ctx.get("queryData")
    if isinstance(query_data, str):
        try:
            query_data = json.loads(query_data)
        except Exception:
            return None
    if not isinstance(query_data, dict):
        return None
    queries = query_data.get("queries")
    if not isinstance(queries, list):
        return None

    for query in queries:
        if not isinstance(query, dict):
            continue
        state = query.get("state")
        data = state.get("data") if isinstance(state, dict) else None
        if not isinstance(data, dict) or not isinstance(data.get("results"), list):
            continue

        seen: set[str] = set()
        items: list[WorkshopItem] = []
        for entry in data["results"]:
            if not isinstance(entry, dict):
                continue
            item = _parse_ssr_result_entry(entry)
            if item is not None and item.id not in seen:
                seen.add(item.id)
                items.append(item)

        try:
            cur_p = int(data.get("current_page", current_page) or current_page)
        except (TypeError, ValueError):
            cur_p = current_page
        try:
            total_p = int(data.get("total_pages", 1) or 1)
        except (TypeError, ValueError):
            total_p = 1
        return items, (cur_p < total_p)

    return None


def parse_browse_html(html: str, *, current_page: int = 1) -> tuple[list[WorkshopItem], bool]:
    """Parse Steam Workshop browse page HTML (React SSR JSON or legacy markup)."""
    ssr = _parse_ssr_browse_json(html, current_page=current_page)
    if ssr is not None:
        return ssr

    parser = _WorkshopBrowseParser(current_page=current_page)
    parser.feed(html)
    parser.close()
    seen: set[str] = set()
    unique: list[WorkshopItem] = []
    for item in parser.items:
        if item.id not in seen:
            seen.add(item.id)
            unique.append(item)
    return unique, parser.has_next


def _infer_type_from_tags(tags: list[str]) -> str:
    for t in tags:
        low = t.strip().lower()
        if low in _TYPE_TAGS:
            return low
    return ""


def _parse_details_entry(entry: dict[str, object]) -> WorkshopItem | None:
    if int(entry.get("result", 0) or 0) != 1:
        return None
    return _parse_ssr_result_entry(entry)


def fetch_item_details(ids: list[str], *, timeout: float = 8.0) -> dict[str, WorkshopItem]:
    """Fetch metadata for Workshop item IDs using Steam's public details endpoint."""
    clean_ids = [str(i).strip() for i in ids if str(i).strip().isdigit()]
    if not clean_ids:
        return {}
    form: dict[str, str] = {"itemcount": str(len(clean_ids))}
    for idx, wid in enumerate(clean_ids):
        form[f"publishedfileids[{idx}]"] = wid
    data = urlencode(form).encode("utf-8")
    req = Request(
        WORKSHOP_DETAILS_ENDPOINT,
        data=data,
        headers={"User-Agent": _USER_AGENT, "Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    with urlopen(req, timeout=timeout) as resp:
        payload = json.loads(resp.read().decode("utf-8", errors="ignore"))

    details = (
        payload.get("response", {}).get("publishedfiledetails", [])
        if isinstance(payload, dict)
        else []
    )
    result: dict[str, WorkshopItem] = {}
    if isinstance(details, list):
        for entry in details:
            if isinstance(entry, dict):
                item = _parse_details_entry(entry)
                if item is not None:
                    result[item.id] = item
    return result


def browse_workshop(
    query: str = "",
    sort: str = "trend",
    page: int = 1,
    category: str = "All",
    rating: str = "Everyone",
    *,
    enrich: bool = True,
    timeout: float = 10.0,
) -> tuple[list[WorkshopItem], bool]:
    """Browse Steam Workshop or look up a specific item ID/URL directly."""
    direct_id = extract_workshop_id(query)
    if direct_id is not None:
        details = fetch_item_details([direct_id], timeout=timeout)
        item = details.get(direct_id)
        return ([item] if item is not None else []), False

    url = build_browse_url(query=query, sort=sort, page=page, category=category, rating=rating)
    req = Request(url, headers={"User-Agent": _USER_AGENT, "Accept-Language": "en-US,en;q=0.9"})
    with urlopen(req, timeout=timeout) as resp:
        html = resp.read().decode("utf-8", errors="ignore")

    items, has_next = parse_browse_html(html, current_page=page)

    # Tertiary fallback if neither SSR JSON nor legacy cards matched but item links exist
    if not items:
        fallback_ids = list(dict.fromkeys(_FILE_ID_LINK_RE.findall(html)))[:30]
        if fallback_ids:
            try:
                details_map = fetch_item_details(fallback_ids, timeout=min(timeout, 8.0))
                items = [details_map[wid] for wid in fallback_ids if wid in details_map]
                has_next = len(fallback_ids) >= 24
                return items, has_next
            except Exception:
                pass

    already_enriched = bool(items) and any(
        it.tags or it.subscriptions > 0 or it.file_size > 0 for it in items
    )
    if enrich and items and not already_enriched:
        try:
            details_map = fetch_item_details([it.id for it in items], timeout=min(timeout, 8.0))
            merged: list[WorkshopItem] = []
            for it in items:
                det = details_map.get(it.id)
                if det is None:
                    merged.append(it)
                else:
                    merged.append(
                        replace(
                            det,
                            author=it.author or det.author,
                            title=det.title or it.title,
                            preview_url=it.preview_url or det.preview_url,
                        )
                    )
            items = merged
        except Exception:
            pass
    return items, has_next


def get_workshop_thumb_cache_dir() -> Path:
    """Return the XDG cache directory for remote Steam Workshop preview thumbnails."""
    xdg = os.environ.get("XDG_CACHE_HOME")
    base = Path(xdg) if xdg else Path.home() / ".cache"
    return base / "linux-wallpaperengine-gui" / "workshop-thumbs"


def fetch_thumbnail_bytes(
    url: str,
    *,
    cache_dir: Path | None = None,
    timeout: float = 8.0,
) -> bytes | None:
    """Download and cache an HTTPS Workshop preview thumbnail; return bytes or None."""
    clean_url = url.strip()
    if not clean_url.startswith("https://"):
        return None
    root = (cache_dir if cache_dir is not None else get_workshop_thumb_cache_dir()).resolve()
    digest = hashlib.sha256(clean_url.encode("utf-8")).hexdigest()[:24]
    cache_file = root / f"{digest}.img"
    try:
        if cache_file.is_file() and cache_file.stat().st_size > 0:
            return cache_file.read_bytes()
    except OSError:
        pass

    try:
        req = Request(clean_url, headers={"User-Agent": _USER_AGENT})
        with urlopen(req, timeout=timeout) as resp:
            data = resp.read()
        if not data:
            return None
        try:
            root.mkdir(parents=True, exist_ok=True)
            cache_file.write_bytes(data)
        except OSError:
            pass
        return data
    except Exception:
        return None
