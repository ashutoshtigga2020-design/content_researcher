"""Pluggable storage backend protocol with LocalDiskStorage and CloudflareR2Storage."""

import asyncio
from pathlib import Path
from typing import Protocol
from urllib.parse import quote

import boto3
from botocore.exceptions import ClientError

from app.core.config import Settings


class StorageBackend(Protocol):
    """Async storage interface for keyframe JPEGs and binary assets."""

    async def put_bytes(
        self,
        key: str,
        data: bytes,
        *,
        content_type: str = "image/jpeg",
    ) -> str:
        """Persist bytes under `key` and return the canonical key."""

    async def get_bytes(self, key: str) -> bytes:
        """Retrieve raw bytes for `key`. Raises FileNotFoundError if absent."""

    async def exists(self, key: str) -> bool:
        """Return True if `key` exists in storage."""

    def public_url(self, key: str) -> str:
        """Return a URL suitable for frontend/worker retrieval of `key`."""


class LocalDiskStorage:
    """Stores keyframes locally under `<local_data_dir>/keyframes/`."""

    def __init__(self, base_dir: Path) -> None:
        self._root = (base_dir / "keyframes").resolve()
        self._root.mkdir(parents=True, exist_ok=True)

    @property
    def root(self) -> Path:
        """Return resolved keyframes root directory."""
        return self._root

    def _safe_path(self, key: str) -> Path:
        normalized = key.lstrip("/").replace("\\", "/")
        candidate = (self._root / normalized).resolve()
        if self._root not in candidate.parents and candidate != self._root:
            raise ValueError(f"Unsafe storage key outside root: {key!r}")
        return candidate

    async def put_bytes(
        self,
        key: str,
        data: bytes,
        *,
        content_type: str = "image/jpeg",
    ) -> str:
        """Write bytes atomically to disk under keyframes root."""
        del content_type
        target = self._safe_path(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        await asyncio.to_thread(target.write_bytes, data)
        return key.lstrip("/").replace("\\", "/")

    async def get_bytes(self, key: str) -> bytes:
        """Read bytes from local disk; raises FileNotFoundError if missing."""
        target = self._safe_path(key)
        if not target.is_file():
            raise FileNotFoundError(f"Keyframe not found: {key}")
        return await asyncio.to_thread(target.read_bytes)

    async def exists(self, key: str) -> bool:
        """Check if key exists on local disk."""
        target = self._safe_path(key)
        return await asyncio.to_thread(target.is_file)

    def public_url(self, key: str) -> str:
        """Return FastAPI keyframe serving endpoint path."""
        clean = key.lstrip("/").replace("\\", "/")
        return f"/api/v1/candidates/keyframes/{quote(clean, safe='/')}"


class CloudflareR2Storage:
    """S3-compatible Cloudflare R2 storage backend using boto3 via asyncio.to_thread."""

    def __init__(
        self,
        *,
        account_id: str,
        access_key_id: str,
        secret_access_key: str,
        bucket_name: str,
        public_base_url: str = "",
    ) -> None:
        self._bucket = bucket_name
        self._public_base_url = public_base_url.rstrip("/")
        self._endpoint_url = f"https://{account_id}.r2.cloudflarestorage.com"
        self._client = boto3.client(
            "s3",
            endpoint_url=self._endpoint_url,
            aws_access_key_id=access_key_id,
            aws_secret_access_key=secret_access_key,
            region_name="auto",
        )

    async def put_bytes(
        self,
        key: str,
        data: bytes,
        *,
        content_type: str = "image/jpeg",
    ) -> str:
        """Upload object bytes to Cloudflare R2 bucket."""
        clean_key = key.lstrip("/")
        await asyncio.to_thread(
            self._client.put_object,
            Bucket=self._bucket,
            Key=clean_key,
            Body=data,
            ContentType=content_type,
        )
        return clean_key

    async def get_bytes(self, key: str) -> bytes:
        """Download object bytes from Cloudflare R2 bucket."""
        clean_key = key.lstrip("/")

        def _fetch() -> bytes:
            try:
                resp = self._client.get_object(Bucket=self._bucket, Key=clean_key)
                return bytes(resp["Body"].read())
            except ClientError as exc:
                code = exc.response.get("Error", {}).get("Code", "")
                if code in ("NoSuchKey", "404"):
                    raise FileNotFoundError(f"R2 key not found: {clean_key}") from exc
                raise

        return await asyncio.to_thread(_fetch)

    async def exists(self, key: str) -> bool:
        """Check whether an object exists in Cloudflare R2."""
        clean_key = key.lstrip("/")

        def _head() -> bool:
            try:
                self._client.head_object(Bucket=self._bucket, Key=clean_key)
                return True
            except ClientError:
                return False

        return await asyncio.to_thread(_head)

    def public_url(self, key: str) -> str:
        """Return public R2 URL if configured, otherwise fallback to API proxy path."""
        clean = key.lstrip("/")
        if self._public_base_url:
            return f"{self._public_base_url}/{quote(clean, safe='/')}"
        return f"/api/v1/candidates/keyframes/{quote(clean, safe='/')}"


def build_storage_backend(settings: Settings) -> StorageBackend:
    """Instantiate configured StorageBackend (`local` or `r2`)."""
    if settings.storage_backend == "r2":
        return CloudflareR2Storage(
            account_id=settings.r2_account_id,
            access_key_id=settings.r2_access_key_id,
            secret_access_key=settings.r2_secret_access_key,
            bucket_name=settings.r2_bucket_name,
            public_base_url=settings.r2_public_base_url,
        )
    return LocalDiskStorage(settings.resolved_local_data_dir())
