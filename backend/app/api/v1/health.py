"""Health check endpoint verifying MongoDB, ffmpeg, and storage readiness."""

from typing import Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel

from app.core.config import Settings
from app.core.db import DatabaseManager
from app.services.frame_extractor import resolve_binary

router = APIRouter(tags=["health"])


class HealthResponse(BaseModel):
    """System readiness payload for `GET /api/v1/health`."""

    status: Literal["ok", "degraded"]
    database: Literal["ok", "error"]
    ffmpeg_available: bool
    storage_backend: str
    storage_ready: bool
    vlm_provider: str


@router.get("/health", response_model=HealthResponse)
async def health_check(request: Request) -> HealthResponse:
    """Check MongoDB connectivity, ffmpeg availability, and storage backend readiness."""
    db: DatabaseManager = request.app.state.db
    settings: Settings = request.app.state.settings

    db_ok = await db.ping()
    ffmpeg_ok = resolve_binary("ffmpeg") is not None

    if settings.storage_backend == "local":
        data_dir = settings.resolved_local_data_dir()
        data_dir.mkdir(parents=True, exist_ok=True)
        storage_ready = data_dir.exists() and data_dir.is_dir()
    else:
        storage_ready = bool(
            settings.r2_account_id
            and settings.r2_access_key_id
            and settings.r2_secret_access_key
            and settings.r2_bucket_name
        )

    overall: Literal["ok", "degraded"] = "ok" if (db_ok and storage_ready) else "degraded"
    return HealthResponse(
        status=overall,
        database="ok" if db_ok else "error",
        ffmpeg_available=ffmpeg_ok,
        storage_backend=settings.storage_backend,
        storage_ready=storage_ready,
        vlm_provider=settings.vlm_provider,
    )
