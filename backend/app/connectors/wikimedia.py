"""Wikimedia Commons video connector using MediaWiki API and extmetadata."""

import html
import logging
import re
from typing import Any
from urllib.parse import quote

import httpx

from app.connectors.base import AsyncRateLimiter, BaseConnector, NormalizedCandidate
from app.core.config import Settings
from app.models.job import Orientation, SourcePlatform

logger = logging.getLogger(__name__)

WIKIMEDIA_API_URL = "https://commons.wikimedia.org/w/api.php"
VIDEO_EXTENSIONS = (".webm", ".ogv", ".ogg", ".mp4", ".mov")
_HTML_TAG_RE = re.compile(r"<[^>]+>")


def _strip_html(value: str) -> str:
    """Remove HTML tags and unescape HTML entities cleanly."""
    cleaned = _HTML_TAG_RE.sub(" ", value)
    return " ".join(html.unescape(cleaned).split())


def _ext_value(extmetadata: dict[str, Any], key: str) -> str:
    """Safely extract a string value from MediaWiki `extmetadata`."""
    entry = extmetadata.get(key)
    if isinstance(entry, dict):
        raw = entry.get("value", "")
        return _strip_html(str(raw)) if raw is not None else ""
    if isinstance(entry, str):
        return _strip_html(entry)
    return ""


def _is_video_item(mime: str, url: str) -> bool:
    """Return True if MIME type or file URL represents a video asset."""
    lower_mime = mime.lower()
    if lower_mime.startswith("video/") or lower_mime == "application/ogg":
        return True
    lower_url = url.lower().split("?")[0]
    return lower_url.endswith(VIDEO_EXTENSIONS)


class WikimediaConnector(BaseConnector):
    """Queries Wikimedia Commons File namespace (ns=6) for video candidates."""

    platform: SourcePlatform = "wikimedia"

    def __init__(
        self,
        settings: Settings,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._settings = settings
        self._client = client
        self._limiter = AsyncRateLimiter(min_interval_sec=0.25)

    async def search(
        self,
        query: str,
        *,
        orientation: Orientation = "any",
        limit: int = 25,
    ) -> list[NormalizedCandidate]:
        """Search Wikimedia Commons for video files and parse `extmetadata`."""
        await self._limiter.acquire()
        params: dict[str, Any] = {
            "action": "query",
            "format": "json",
            "generator": "search",
            "gsrnamespace": 6,
            "gsrsearch": f"{query} filetype:video",
            "gsrlimit": min(max(limit, 1), 50),
            "prop": "imageinfo",
            "iiprop": "url|extmetadata|size|mime|duration",
            "iiurlwidth": 640,
        }
        headers = {"User-Agent": self._settings.wikimedia_user_agent}

        close_client = self._client is None
        client = self._client or httpx.AsyncClient(timeout=20.0)
        try:
            resp = await client.get(WIKIMEDIA_API_URL, params=params, headers=headers)
            resp.raise_for_status()
            data = resp.json()
            if data.get("error", {}).get("code") == "cirrussearch-too-busy-error":
                logger.warning(
                    "Wikimedia CirrusSearch busy for query=%r; falling back to category lookup",
                    query,
                )
                cat_title = "Category:" + "_".join(query.strip().split())
                fallback_params: dict[str, Any] = {
                    "action": "query",
                    "format": "json",
                    "generator": "categorymembers",
                    "gcmtitle": cat_title,
                    "gcmtype": "file",
                    "gcmlimit": min(max(limit, 1), 50),
                    "prop": "imageinfo",
                    "iiprop": "url|extmetadata|size|mime|duration",
                    "iiurlwidth": 640,
                }
                fb_resp = await client.get(
                    WIKIMEDIA_API_URL, params=fallback_params, headers=headers
                )
                fb_resp.raise_for_status()
                data = fb_resp.json()
        except Exception as exc:
            logger.warning("Wikimedia search failed for query=%r: %s", query, exc)
            return []
        finally:
            if close_client:
                await client.aclose()

        pages = data.get("query", {}).get("pages", {})
        if not isinstance(pages, dict):
            return []

        results: list[NormalizedCandidate] = []
        for page_id, page in pages.items():
            if not isinstance(page, dict):
                continue
            imageinfo_list = page.get("imageinfo")
            if not isinstance(imageinfo_list, list) or not imageinfo_list:
                continue
            info = imageinfo_list[0]
            if not isinstance(info, dict):
                continue

            mime = str(info.get("mime") or "")
            stream_url = str(info.get("url") or "")
            if not _is_video_item(mime, stream_url):
                continue

            width = info.get("width")
            height = info.get("height")
            if orientation == "landscape" and width and height and width < height:
                continue
            if orientation == "vertical" and width and height and height <= width:
                continue

            ext = info.get("extmetadata")
            ext_dict = ext if isinstance(ext, dict) else {}

            title = str(page.get("title") or f"File:{page_id}")
            clean_title = title.removeprefix("File:")
            desc_url = str(
                info.get("descriptionurl")
                or f"https://commons.wikimedia.org/wiki/{quote(title.replace(' ', '_'))}"
            )
            license_short = _ext_value(ext_dict, "LicenseShortName")
            usage_terms = _ext_value(ext_dict, "UsageTerms")
            raw_license = license_short or usage_terms
            artist = _ext_value(ext_dict, "Artist") or _ext_value(ext_dict, "Credit")
            description = _ext_value(ext_dict, "ImageDescription")
            categories_raw = _ext_value(ext_dict, "Categories")
            categories = [c.strip() for c in categories_raw.split("|") if c.strip()]

            duration_val = info.get("duration")
            duration_sec = float(duration_val) if isinstance(duration_val, (int, float)) else None

            results.append(
                NormalizedCandidate(
                    platform="wikimedia",
                    source_id=str(page.get("pageid") or page_id),
                    source_url=desc_url,
                    stream_url=stream_url or None,
                    thumbnail_url=info.get("thumburl"),
                    title=clean_title,
                    description=description,
                    uploader_name=artist or "Wikimedia Commons",
                    uploader_url=desc_url,
                    raw_license=raw_license,
                    categories=categories,
                    duration_sec=duration_sec,
                    width=int(width) if isinstance(width, int) else None,
                    height=int(height) if isinstance(height, int) else None,
                    extra_metadata={"mime": mime, "usage_terms": usage_terms},
                )
            )
        return results
