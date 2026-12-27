"""Async MongoDB connection manager, collection accessors, and index bootstrap."""

from typing import Any

from pymongo import ASCENDING, AsyncMongoClient, IndexModel
from pymongo.asynchronous.collection import AsyncCollection
from pymongo.asynchronous.database import AsyncDatabase

API_QUERY_CACHE_TTL_SECONDS = 604800  # 7 days


class DatabaseManager:
    """Manages an async PyMongo client and ClipVault collections."""

    def __init__(self, mongodb_uri: str, mongodb_db: str) -> None:
        self._uri = mongodb_uri
        self._db_name = mongodb_db
        self._client: AsyncMongoClient[dict[str, Any]] | None = None
        self._db: AsyncDatabase[dict[str, Any]] | None = None

    async def connect(self) -> None:
        """Initialize the async MongoDB client and select the database."""
        if self._client is None:
            self._client = AsyncMongoClient(self._uri, tz_aware=True)
            self._db = self._client[self._db_name]

    async def close(self) -> None:
        """Close the async MongoDB client cleanly."""
        if self._client is not None:
            await self._client.close()
            self._client = None
            self._db = None

    @property
    def db(self) -> AsyncDatabase[dict[str, Any]]:
        """Return the active async database handle."""
        if self._db is None:
            raise RuntimeError("DatabaseManager is not connected. Call connect() first.")
        return self._db

    @property
    def search_jobs(self) -> AsyncCollection[dict[str, Any]]:
        """Return the `search_jobs` collection."""
        return self.db["search_jobs"]

    @property
    def video_candidates(self) -> AsyncCollection[dict[str, Any]]:
        """Return the `video_candidates` collection."""
        return self.db["video_candidates"]

    @property
    def api_query_cache(self) -> AsyncCollection[dict[str, Any]]:
        """Return the `api_query_cache` collection."""
        return self.db["api_query_cache"]

    async def ping(self) -> bool:
        """Return True if MongoDB responds to ping."""
        try:
            res = await self.db.command("ping")
            return bool(res.get("ok"))
        except Exception:
            return False

    async def ensure_indexes(self) -> None:
        """Create all mandatory ClipVault indexes idempotently."""
        candidate_indexes = [
            IndexModel(
                [("platform", ASCENDING), ("source_id", ASCENDING)],
                unique=True,
                name="uniq_platform_source_id",
            ),
            IndexModel(
                [("pipeline_status", ASCENDING), ("lease_expires_at", ASCENDING)],
                name="idx_queue_status_lease",
            ),
            IndexModel(
                [("job_ids", ASCENDING)],
                name="idx_job_ids",
            ),
        ]
        await self.video_candidates.create_indexes(candidate_indexes)

        cache_indexes = [
            IndexModel(
                [("cache_key", ASCENDING)],
                unique=True,
                name="uniq_cache_key",
            ),
            IndexModel(
                [("created_at", ASCENDING)],
                expireAfterSeconds=API_QUERY_CACHE_TTL_SECONDS,
                name="ttl_created_at_7d",
            ),
        ]
        await self.api_query_cache.create_indexes(cache_indexes)
