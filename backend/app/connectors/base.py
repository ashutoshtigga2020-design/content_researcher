"""Connector base interface, NormalizedCandidate DTO, rate limiting, and query cache helpers."""

import asyncio
import hashlib
import json
import time
from abc import ABC, abstractmethod
from typing import Any

from pydantic import BaseModel, Field

from app.core.db import DatabaseManager
from app.models.job import Orientation, SourcePlatform, utc_now


class NormalizedCandidate(BaseModel):
    """Normalized metadata DTO emitted by a platform connector before Stage 2 legal gating."""

    platform: SourcePlatform
    source_id: str
    source_url: str
    stream_url: str | None = None
    thumbnail_url: str | None = None
    title: str
    description: str = ""
    uploader_name: str = ""
    uploader_url: str | None = None
    raw_license: str = ""
    categories: list[str] = Field(default_factory=list)
    duration_sec: float | None = None
    width: int | None = None
    height: int | None = None
    extra_metadata: dict[str, Any] = Field(default_factory=dict)


class AsyncRateLimiter:
    """Async minimum-interval rate limiter for polite external API access."""

    def __init__(self, min_interval_sec: float = 0.2) -> None:
        self._min_interval = min_interval_sec
        self._lock = asyncio.Lock()
        self._last_call = 0.0

    async def acquire(self) -> None:
        """Wait if necessary so consecutive calls stay spaced by `min_interval_sec`."""
        async with self._lock:
            now = time.monotonic()
            wait_for = self._min_interval - (now - self._last_call)
            if wait_for > 0:
                await asyncio.sleep(wait_for)
            self._last_call = time.monotonic()


def compute_cache_key(
    platform: str,
    query: str,
    filters: dict[str, Any] | None = None,
) -> str:
    """Compute a deterministic SHA-256 cache key for `(platform, normalized_query, filters)`."""
    normalized_query = " ".join(query.strip().lower().split())
    filters_json = json.dumps(filters or {}, sort_keys=True, separators=(",", ":"))
    raw = f"{platform}|{normalized_query}|{filters_json}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


async def get_cached_payload(
    db: DatabaseManager,
    cache_key: str,
) -> list[dict[str, Any]] | None:
    """Return cached connector payload list if present in `api_query_cache`."""
    doc = await db.api_query_cache.find_one({"cache_key": cache_key})
    if doc is None:
        return None
    payload = doc.get("payload")
    return payload if isinstance(payload, list) else None


async def set_cached_payload(
    db: DatabaseManager,
    cache_key: str,
    platform: str,
    payload: list[dict[str, Any]],
) -> None:
    """Upsert connector results into `api_query_cache` (7-day TTL enforced by index)."""
    await db.api_query_cache.update_one(
        {"cache_key": cache_key},
        {
            "$set": {
                "cache_key": cache_key,
                "platform": platform,
                "payload": payload,
                "created_at": utc_now(),
            }
        },
        upsert=True,
    )


class BaseConnector(ABC):
    """Abstract base class for all ClipVault video source connectors."""

    platform: SourcePlatform

    @abstractmethod
    async def search(
        self,
        query: str,
        *,
        orientation: Orientation = "any",
        limit: int = 25,
    ) -> list[NormalizedCandidate]:
        """Search the platform for video candidates matching `query`."""
