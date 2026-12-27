"""Pexels and Pixabay royalty-free stock video connectors."""

import logging
from typing import Any

import httpx

from app.connectors.base import AsyncRateLimiter, BaseConnector, NormalizedCandidate
from app.core.config import Settings
from app.models.job import Orientation, SourcePlatform

logger = logging.getLogger(__name__)

PEXELS_VIDEO_SEARCH_URL = "https://api.pexels.com/videos/search"
PIXABAY_VIDEO_SEARCH_URL = "https://pixabay.com/api/videos/"


def _matches_orientation(
    width: int | None,
    height: int | None,
    orientation: Orientation,
) -> bool:
    """Return True if dimensions match requested orientation."""
    if orientation == "any" or not width or not height:
        return True
    if orientation == "landscape":
        return width >= height
    return height > width


class PexelsConnector(BaseConnector):
    """Pexels Video API connector (landscape and 9:16 vertical)."""

    platform: SourcePlatform = "pexels"

    def __init__(
        self,
        settings: Settings,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._settings = settings
        self._client = client
        self._limiter = AsyncRateLimiter(min_interval_sec=0.15)

    async def search(
        self,
        query: str,
        *,
        orientation: Orientation = "any",
        limit: int = 20,
    ) -> list[NormalizedCandidate]:
        """Search Pexels videos; skips gracefully if `PEXELS_API_KEY` is unset."""
        if not self._settings.pexels_api_key:
            logger.warning("PEXELS_API_KEY is unset; skipping Pexels search.")
            return []

        await self._limiter.acquire()
        params: dict[str, Any] = {
            "query": query,
            "per_page": min(max(limit, 1), 80),
        }
        if orientation == "landscape":
            params["orientation"] = "landscape"
        elif orientation == "vertical":
            params["orientation"] = "portrait"

        headers = {"Authorization": self._settings.pexels_api_key}
        close_client = self._client is None
        client = self._client or httpx.AsyncClient(timeout=20.0)
        try:
            resp = await client.get(PEXELS_VIDEO_SEARCH_URL, params=params, headers=headers)
            resp.raise_for_status()
            videos = resp.json().get("videos", [])
            if not isinstance(videos, list):
                return []

            results: list[NormalizedCandidate] = []
            for video in videos:
                if not isinstance(video, dict):
                    continue
                vid = str(video.get("id") or "")
                if not vid:
                    continue
                width = video.get("width")
                height = video.get("height")
                if not _matches_orientation(width, height, orientation):
                    continue

                video_files = video.get("video_files") or []
                best_file: dict[str, Any] | None = None
                for vf in video_files:
                    if not isinstance(vf, dict):
                        continue
                    if (
                        vf.get("file_type") == "video/mp4"
                        and vf.get("link")
                        and (
                            best_file is None
                            or (vf.get("width") or 0) > (best_file.get("width") or 0)
                        )
                    ):
                        best_file = vf

                user = video.get("user") or {}
                results.append(
                    NormalizedCandidate(
                        platform="pexels",
                        source_id=vid,
                        source_url=str(video.get("url") or f"https://www.pexels.com/video/{vid}/"),
                        stream_url=best_file.get("link") if best_file else None,
                        thumbnail_url=video.get("image"),
                        title=f"Pexels Video {vid} - {query}",
                        description="",
                        uploader_name=str(user.get("name") or "Pexels Creator"),
                        uploader_url=user.get("url"),
                        raw_license="Pexels License (Royalty-Free)",
                        duration_sec=(
                            float(video["duration"])
                            if isinstance(video.get("duration"), (int, float))
                            else None
                        ),
                        width=int(width) if isinstance(width, int) else None,
                        height=int(height) if isinstance(height, int) else None,
                    )
                )
            return results[:limit]
        except Exception as exc:
            logger.warning("Pexels search failed for query=%r: %s", query, exc)
            return []
        finally:
            if close_client:
                await client.aclose()


class PixabayConnector(BaseConnector):
    """Pixabay Video API connector (landscape and 9:16 vertical)."""

    platform: SourcePlatform = "pixabay"

    def __init__(
        self,
        settings: Settings,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._settings = settings
        self._client = client
        self._limiter = AsyncRateLimiter(min_interval_sec=0.15)

    async def search(
        self,
        query: str,
        *,
        orientation: Orientation = "any",
        limit: int = 20,
    ) -> list[NormalizedCandidate]:
        """Search Pixabay videos; skips gracefully if `PIXABAY_API_KEY` is unset."""
        if not self._settings.pixabay_api_key:
            logger.warning("PIXABAY_API_KEY is unset; skipping Pixabay search.")
            return []

        await self._limiter.acquire()
        params: dict[str, Any] = {
            "key": self._settings.pixabay_api_key,
            "q": query,
            "per_page": min(max(limit, 3), 200),
        }

        close_client = self._client is None
        client = self._client or httpx.AsyncClient(timeout=20.0)
        try:
            resp = await client.get(PIXABAY_VIDEO_SEARCH_URL, params=params)
            resp.raise_for_status()
            hits = resp.json().get("hits", [])
            if not isinstance(hits, list):
                return []

            results: list[NormalizedCandidate] = []
            for hit in hits:
                if not isinstance(hit, dict):
                    continue
                vid = str(hit.get("id") or "")
                if not vid:
                    continue
                videos_map = hit.get("videos") or {}
                chosen = (
                    videos_map.get("large")
                    or videos_map.get("medium")
                    or videos_map.get("small")
                    or {}
                )
                width = chosen.get("width")
                height = chosen.get("height")
                if not _matches_orientation(width, height, orientation):
                    continue

                tags = str(hit.get("tags") or "")
                results.append(
                    NormalizedCandidate(
                        platform="pixabay",
                        source_id=vid,
                        source_url=str(
                            hit.get("pageURL") or f"https://pixabay.com/videos/id-{vid}/"
                        ),
                        stream_url=chosen.get("url") or None,
                        thumbnail_url=chosen.get("thumbnail"),
                        title=tags.title() if tags else f"Pixabay Video {vid}",
                        description=tags,
                        uploader_name=str(hit.get("user") or "Pixabay Creator"),
                        uploader_url=None,
                        raw_license="Pixabay Content License (Royalty-Free)",
                        duration_sec=(
                            float(hit["duration"])
                            if isinstance(hit.get("duration"), (int, float))
                            else None
                        ),
                        width=int(width) if isinstance(width, int) else None,
                        height=int(height) if isinstance(height, int) else None,
                    )
                )
            return results[:limit]
        except Exception as exc:
            logger.warning("Pixabay search failed for query=%r: %s", query, exc)
            return []
        finally:
            if close_client:
                await client.aclose()
