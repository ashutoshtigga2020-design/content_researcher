"""Reels/Shorts screenshot reverse-reference tracing endpoint."""

from fastapi import APIRouter, BackgroundTasks, File, HTTPException, Request, UploadFile, status

from app.core.config import Settings
from app.core.db import DatabaseManager
from app.core.storage import StorageBackend
from app.models.export import ReferenceTraceResponse
from app.services.pipeline import run_job_pipeline
from app.services.reference_tracer import trace_reference_screenshot

router = APIRouter(prefix="/reference", tags=["reference"])

ALLOWED_IMAGE_TYPES = {"image/png", "image/jpeg", "image/jpg", "image/webp"}


@router.post(
    "/trace",
    response_model=ReferenceTraceResponse,
    status_code=status.HTTP_201_CREATED,
)
async def trace_reference(
    background_tasks: BackgroundTasks,
    request: Request,
    file: UploadFile = File(...),
) -> ReferenceTraceResponse:
    """Analyze an uploaded Reel/Short screenshot and launch an open-archive search job."""
    content_type = (file.content_type or "").lower()
    if content_type and content_type not in ALLOWED_IMAGE_TYPES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported image content type: {content_type}",
        )

    image_bytes = await file.read()
    if not image_bytes:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded screenshot file is empty",
        )

    db: DatabaseManager = request.app.state.db
    storage: StorageBackend = request.app.state.storage
    settings: Settings = request.app.state.settings

    response, job = await trace_reference_screenshot(
        image_bytes=image_bytes,
        filename=file.filename or "screenshot.png",
        db=db,
        settings=settings,
    )
    background_tasks.add_task(run_job_pipeline, job.id, db, storage, settings)
    return response
