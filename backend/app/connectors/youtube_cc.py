"""YouTube Data API v3 Creative Commons connector with 7-day cache and 50-ID batching."""

import logging
import re
from typing import Any

import httpx

from app.connectors.base import (
    AsyncRateLimiter,
    BaseConnector,
    NormalizedCandidate,
    compute_cache_key,
    get_cached_payload,
    set_cached_payload,
)
from app.core.config import Settings
from app.core.db import DatabaseManager
from app.models.job import Orientation, SourcePlatform

logger = logging.getLogger(__name__)

YOUTUBE_SEARCH_URL = "https://www.googleapis.com/youtube/v3/search"
YOUTUBE_VIDEOS_URL = "https://www.googleapis.com/youtube/v3/videos"
_ISO_DURATION_RE = re.compile(
    r"^PT(?:(?P<hours>\d+)H)?(?:(?P<minutes>\d+)M)?(?:(?P<seconds>\d+)S)?$"
)


def parse_iso8601_duration(raw: str | None) -> float | None:
    """Parse a YouTube ISO-8601 duration string (e.g. 'PT2M15S') into seconds."""
    if not raw:
        return None
    match = _ISO_DURATION_RE.match(raw.strip())
    if not match:
        return None
    hours = int(match.group("hours") or 0)
    minutes = int(match.group("minutes") or 0)
    seconds = int(match.group("seconds") or 0)
    return float(hours * 3600 + minutes * 60 + seconds)


class YouTubeCCConnector(BaseConnector):
    """Quota-protected YouTube Data API v3 Creative Commons connector."""

    platform: SourcePlatform = "youtube_cc"

    def __init__(
        self,
        settings: Settings,
        db: DatabaseManager | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._settings = settings
        self._db = db
        self._client = client
        self._limiter = AsyncRateLimiter(min_interval_sec=0.1)

    async def search(
        self,
        query: str,
        *,
        orientation: Orientation = "any",
        limit: int = 50,
    ) -> list[NormalizedCandidate]:
        """Search YouTube CC videos, honoring 7-day cache and 50-ID videos.list batching."""
        if not self._settings.youtube_api_key:
            logger.warning("YOUTUBE_API_KEY is unset; skipping YouTube CC search.")
            return []

        cache_key = compute_cache_key(
            platform="youtube_cc",
            query=query,
            filters={"orientation": orientation, "videoLicense": "creativeCommon"},
        )
        if self._db is not None:
            cached = await get_cached_payload(self._db, cache_key)
            if cached is not None:
                return [NormalizedCandidate.model_validate(item) for item in cached[:limit]]

        await self._limiter.acquire()
        search_params: dict[str, Any] = {
            "part": "snippet",
            "type": "video",
            "videoLicense": "creativeCommon",
            "maxResults": 50,
            "q": query,
            "key": self._settings.youtube_api_key,
        }

        close_client = self._client is None
        client = self._client or httpx.AsyncClient(timeout=20.0)
        try:
            search_resp = await client.get(YOUTUBE_SEARCH_URL, params=search_params)
            search_resp.raise_for_status()
            search_data = search_resp.json()
            items = search_data.get("items", [])
            if not isinstance(items, list) or not items:
                return []

            video_ids: list[str] = []
            for item in items:
                if not isinstance(item, dict):
                    continue
                vid = item.get("id", {}).get("videoId")
                if isinstance(vid, str) and vid and vid not in video_ids:
                    video_ids.append(vid)

            if not video_ids:
                return []

            candidates: list[NormalizedCandidate] = []
            # Batch up to 50 video IDs into a single videos.list request
            for i in range(0, len(video_ids), 50):
                batch_ids = video_ids[i : i + 50]
                v_resp = await client.get(
                    YOUTUBE_VIDEOS_URL,
                    params={
                        "part": "snippet,contentDetails,status",
                        "id": ",".join(batch_ids),
                        "key": self._settings.youtube_api_key,
                    },
                )
                v_resp.raise_for_status()
                v_items = v_resp.json().get("items", [])
                if not isinstance(v_items, list):
                    continue

                for video in v_items:
                    if not isinstance(video, dict):
                        continue
                    status_obj = video.get("status") or {}
                    if status_obj.get("license") != "creativeCommon":
                        continue

                    vid = str(video.get("id") or "")
                    if not vid:
                        continue
                    snippet = video.get("snippet") or {}
                    content_details = video.get("contentDetails") or {}
                    thumbs = snippet.get("thumbnails") or {}
                    thumb_url = (
                        (thumbs.get("maxres") or {}).get("url")
                        or (thumbs.get("high") or {}).get("url")
                        or (thumbs.get("default") or {}).get("url")
                    )
                    channel_id = snippet.get("channelId")
                    channel_url = (
                        f"https://www.youtube.com/channel/{channel_id}"
                        if channel_id
                        else None
                    )

                    candidates.append(
                        NormalizedCandidate(
                            platform="youtube_cc",
                            source_id=vid,
                            source_url=f"https://www.youtube.com/watch?v={vid}",
                            stream_url=None,
                            thumbnail_url=thumb_url,
                            title=str(snippet.get("title") or vid),
                            description=str(snippet.get("description") or ""),
                            uploader_name=str(snippet.get("channelTitle") or ""),
                            uploader_url=channel_url,
                            raw_license="CC BY 3.0 (YouTube Creative Commons)",
                            duration_sec=parse_iso8601_duration(content_details.get("duration")),
                        )
                    )

            if self._db is not None:
                await set_cached_payload(
                    self._db,
                    cache_key,
                    platform="youtube_cc",
                    payload=[c.model_dump() for c in candidates],
                )
            return candidates[:limit]
        except Exception as exc:
            logger.warning("YouTube CC search failed for query=%r: %s", query, exc)
            return []
        finally:
            if close_client:
                await client.aclose()
