"""Video candidate listing, human review updates, and keyframe serving endpoints."""

from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request, Response, status
from pymongo import DESCENDING

from app.core.db import DatabaseManager
from app.core.storage import StorageBackend
from app.models.candidate import CandidateStatus, ReviewUpdate, TrustTier, VideoCandidate
from app.models.job import SourcePlatform, utc_now
from app.services.lease_queue import recompute_job_counts

router = APIRouter(prefix="/candidates", tags=["candidates"])


@router.get("/keyframes/{key:path}")
async def get_keyframe_image(key: str, request: Request) -> Response:
    """Serve a stored JPEG keyframe cleanly from the active StorageBackend."""
    storage: StorageBackend = request.app.state.storage
    try:
        data = await storage.get_bytes(key)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Keyframe not found"
        ) from exc
    return Response(content=data, media_type="image/jpeg")


@router.get("", response_model=list[VideoCandidate])
async def list_candidates(
    request: Request,
    job_id: str | None = Query(default=None),
    pipeline_status: CandidateStatus | None = Query(default=None, alias="status"),
    platform: SourcePlatform | None = Query(default=None),
    trust_tier: TrustTier | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
) -> list[VideoCandidate]:
    """List video candidates filtered by job, status, platform, and trust tier."""
    db: DatabaseManager = request.app.state.db
    query: dict[str, Any] = {}
    if job_id:
        query["job_ids"] = job_id
    if pipeline_status:
        query["pipeline_status"] = pipeline_status
    if platform:
        query["platform"] = platform
    if trust_tier:
        query["uploader_trust_tier"] = trust_tier

    cursor = db.video_candidates.find(query).sort("created_at", DESCENDING).limit(limit)
    docs = await cursor.to_list(length=limit)
    return [VideoCandidate.model_validate(d) for d in docs]


@router.get("/{candidate_id}", response_model=VideoCandidate)
async def get_candidate(candidate_id: str, request: Request) -> VideoCandidate:
    """Retrieve a single video candidate by ID."""
    db: DatabaseManager = request.app.state.db
    doc = await db.video_candidates.find_one({"_id": candidate_id})
    if doc is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Candidate not found")
    return VideoCandidate.model_validate(doc)


@router.patch("/{candidate_id}/review", response_model=VideoCandidate)
async def review_candidate(
    candidate_id: str,
    payload: ReviewUpdate,
    request: Request,
) -> VideoCandidate:
    """Persist human verification or rejection from Review Studio and refresh job counts."""
    db: DatabaseManager = request.app.state.db
    doc = await db.video_candidates.find_one({"_id": candidate_id})
    if doc is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Candidate not found")

    update_fields: dict[str, Any] = {
        "pipeline_status": payload.decision,
        "updated_at": utc_now(),
    }
    if payload.human_notes is not None:
        update_fields["human_notes"] = payload.human_notes

    await db.video_candidates.update_one({"_id": candidate_id}, {"$set": update_fields})
    updated = await db.video_candidates.find_one({"_id": candidate_id})
    candidate = VideoCandidate.model_validate(updated)

    for job_id in candidate.job_ids:
        await recompute_job_counts(db, job_id)

    return candidate
