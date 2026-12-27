"""Verified clip export bundle and YouTube attribution endpoints."""

from fastapi import APIRouter, HTTPException, Request, status

from app.core.config import Settings
from app.core.db import DatabaseManager
from app.models.export import ExportManifest
from app.services.exporter import export_verified_job, get_export_manifest

router = APIRouter(prefix="/exports", tags=["exports"])


@router.post("/{job_id}", response_model=ExportManifest, status_code=status.HTTP_201_CREATED)
async def trigger_job_export(job_id: str, request: Request) -> ExportManifest:
    """Export all HUMAN_VERIFIED clips for `job_id` and generate `youtube_credits.txt`."""
    db: DatabaseManager = request.app.state.db
    settings: Settings = request.app.state.settings
    try:
        return await export_verified_job(job_id=job_id, db=db, settings=settings)
    except KeyError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Job not found"
        ) from exc


@router.get("/{job_id}", response_model=ExportManifest)
async def fetch_job_export(job_id: str, request: Request) -> ExportManifest:
    """Retrieve the persisted `ExportManifest` for a previously exported job."""
    db: DatabaseManager = request.app.state.db
    settings: Settings = request.app.state.settings
    manifest = await get_export_manifest(job_id=job_id, db=db, settings=settings)
    if manifest is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Export bundle not found for this job",
        )
    return manifest
