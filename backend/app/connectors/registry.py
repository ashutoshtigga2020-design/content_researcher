"""Async connector fan-out orchestrator with bounded concurrency and test connector mode."""

import asyncio
import logging

import httpx

from app.connectors.base import BaseConnector, NormalizedCandidate
from app.connectors.internet_archive import InternetArchiveConnector
from app.connectors.pexels_pixabay import PexelsConnector, PixabayConnector
from app.connectors.wikimedia import WikimediaConnector
from app.connectors.youtube_cc import YouTubeCCConnector
from app.core.config import Settings
from app.core.db import DatabaseManager
from app.models.job import Orientation, SourcePlatform

logger = logging.getLogger(__name__)


def _build_test_candidates(
    query: str,
    sources: list[SourcePlatform],
) -> list[NormalizedCandidate]:
    """Return deterministic synthetic candidates for E2E testing (`ENABLE_TEST_CONNECTOR=true`)."""
    slug = "_".join(query.lower().split())[:24] or "topic"
    items: list[NormalizedCandidate] = []
    if "wikimedia" in sources:
        items.append(
            NormalizedCandidate(
                platform="wikimedia",
                source_id=f"test_wm_clean_{slug}",
                source_url=f"https://commons.wikimedia.org/wiki/File:Test_{slug}_1933.webm",
                stream_url=None,
                thumbnail_url=None,
                title=f"{query} 1933 Archival Film (NFSA)",
                description="Authentic 1933 archival public domain footage.",
                uploader_name="National Film and Sound Archive",
                uploader_url="https://commons.wikimedia.org/wiki/User:NFSA",
                raw_license="Public domain",
                duration_sec=18.0,
                width=1280,
                height=720,
            )
        )
        items.append(
            NormalizedCandidate(
                platform="wikimedia",
                source_id=f"test_wm_nc_{slug}",
                source_url=f"https://commons.wikimedia.org/wiki/File:Test_{slug}_NC.webm",
                stream_url=None,
                thumbnail_url=None,
                title=f"{query} Non-Commercial Clip",
                description="Restricted non-commercial sample.",
                uploader_name="Archive Contributor",
                raw_license="CC BY-NC 4.0",
                duration_sec=12.0,
                width=1280,
                height=720,
            )
        )
    if "internet_archive" in sources:
        items.append(
            NormalizedCandidate(
                platform="internet_archive",
                source_id=f"test_ia_watermark_{slug}",
                source_url=f"https://archive.org/details/test_ia_watermark_{slug}",
                stream_url=None,
                thumbnail_url=None,
                title=f"{query} [WATERMARK] Newsreel Broadcast",
                description="Archival broadcast clip with TV corner watermark.",
                uploader_name="Prelinger Archives",
                uploader_url="https://archive.org/details/prelinger",
                raw_license="Public Domain Mark 1.0",
                duration_sec=24.0,
                width=1280,
                height=720,
            )
        )
    if "youtube_cc" in sources:
        items.append(
            NormalizedCandidate(
                platform="youtube_cc",
                source_id=f"test_yt_unknown_{slug}",
                source_url=f"https://www.youtube.com/watch?v=test_{slug}",
                stream_url=None,
                thumbnail_url=None,
                title=f"{query} Rare Documentary Clip",
                description="Reuploaded Creative Commons clip from unverified channel.",
                uploader_name="RandomWildlifeUploads99",
                uploader_url="https://www.youtube.com/channel/UCtest99",
                raw_license="CC BY 3.0",
                duration_sec=30.0,
                width=1280,
                height=720,
            )
        )
    return items


class ConnectorRegistry:
    """Builds enabled connectors and runs bounded async fan-out across queries and sources."""

    def __init__(
        self,
        settings: Settings,
        db: DatabaseManager | None = None,
        client: httpx.AsyncClient | None = None,
        max_concurrency: int = 4,
    ) -> None:
        self._settings = settings
        self._db = db
        self._client = client
        self._max_concurrency = max_concurrency

    def get_connectors(self, sources: list[SourcePlatform]) -> list[BaseConnector]:
        """Instantiate connectors for each requested source platform."""
        connectors: list[BaseConnector] = []
        for source in sources:
            if source == "wikimedia":
                connectors.append(WikimediaConnector(self._settings, client=self._client))
            elif source == "internet_archive":
                connectors.append(InternetArchiveConnector(self._settings, client=self._client))
            elif source == "youtube_cc":
                connectors.append(
                    YouTubeCCConnector(self._settings, db=self._db, client=self._client)
                )
            elif source == "pexels":
                connectors.append(PexelsConnector(self._settings, client=self._client))
            elif source == "pixabay":
                connectors.append(PixabayConnector(self._settings, client=self._client))
        return connectors

    async def discover(
        self,
        queries: list[str],
        sources: list[SourcePlatform],
        *,
        orientation: Orientation = "any",
        per_query_limit: int = 15,
    ) -> list[NormalizedCandidate]:
        """Fan out across `(connector, query)` pairs and deduplicate by `(platform, source_id)`."""
        if self._settings.enable_test_connector:
            primary_query = queries[0] if queries else "sample"
            return _build_test_candidates(primary_query, sources)

        connectors = self.get_connectors(sources)
        if not connectors or not queries:
            return []

        sem = asyncio.Semaphore(self._max_concurrency)

        async def run_one(connector: BaseConnector, q: str) -> list[NormalizedCandidate]:
            async with sem:
                try:
                    return await connector.search(
                        q,
                        orientation=orientation,
                        limit=per_query_limit,
                    )
                except Exception as exc:
                    logger.warning(
                        "Connector %s failed for query=%r: %s",
                        connector.platform,
                        q,
                        exc,
                    )
                    return []

        tasks = [run_one(conn, q) for conn in connectors for q in queries]
        batches = await asyncio.gather(*tasks)

        deduped: list[NormalizedCandidate] = []
        seen: set[tuple[str, str]] = set()
        for batch in batches:
            for item in batch:
                key = (item.platform, item.source_id)
                if key not in seen:
                    seen.add(key)
                    deduped.append(item)
        return deduped
