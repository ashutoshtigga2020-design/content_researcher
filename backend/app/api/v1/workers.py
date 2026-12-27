"""Worker lease claim and verdict submission endpoints."""

import secrets

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status

from app.core.config import Settings
from app.core.db import DatabaseManager
from app.models.candidate import (
    WorkerClaimItem,
    WorkerClaimRequest,
    WorkerClaimResponse,
    WorkerSubmitRequest,
    WorkerSubmitResponse,
)
from app.models.moment import WorkerGroundingClaimItem
from app.services.lease_queue import (
    claim_batch,
    claim_grounding_batch,
    submit_grounding_result,
    submit_verdict,
)

router = APIRouter(prefix="/workers", tags=["workers"])


def verify_worker_token(
    request: Request,
    authorization: str | None = Header(default=None),
) -> None:
    """Validate Bearer token against configured `WORKER_API_TOKEN`."""
    settings: Settings = request.app.state.settings
    expected = settings.worker_api_token
    if not expected:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="WORKER_API_TOKEN is not configured on the server",
        )
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or malformed Authorization Bearer token",
        )
    provided = authorization.removeprefix("Bearer ").strip()
    if not secrets.compare_digest(provided, expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid worker API token",
        )


@router.post(
    "/claim",
    response_model=WorkerClaimResponse,
    dependencies=[Depends(verify_worker_token)],
)
async def claim_candidates(
    payload: WorkerClaimRequest,
    request: Request,
) -> WorkerClaimResponse:
    """Atomically claim a batch of candidates for VLM evaluation."""
    db: DatabaseManager = request.app.state.db
    settings: Settings = request.app.state.settings

    lease_seconds = payload.lease_seconds or settings.worker_lease_seconds
    if payload.task_type == "TEMPORAL_GROUNDING":
        claimed_queries = await claim_grounding_batch(
            db=db,
            worker_id=payload.worker_id,
            limit=payload.limit,
            lease_seconds=lease_seconds,
        )
        grounding_items = [
            WorkerGroundingClaimItem(
                query_id=q.id,
                video_id=q.video_id,
                query_text=q.query_text,
                sub_queries=q.sub_queries,
                boolean_mode=q.boolean_mode,
                coarse_windows=q.coarse_windows,
                lease_expires_at=q.lease_expires_at,  # type: ignore[arg-type]
            )
            for q in claimed_queries
            if q.lease_expires_at is not None
        ]
        return WorkerClaimResponse(
            worker_id=payload.worker_id,
            task_type="TEMPORAL_GROUNDING",
            claimed=[],
            grounding_tasks=grounding_items,
        )

    claimed_docs = await claim_batch(
        db=db,
        worker_id=payload.worker_id,
        limit=payload.limit,
        lease_seconds=lease_seconds,
    )

    items = [
        WorkerClaimItem(
            candidate_id=c.id,
            job_ids=c.job_ids,
            platform=c.platform,
            title=c.title,
            description=c.description,
            uploader_name=c.uploader_name,
            uploader_trust_tier=c.uploader_trust_tier,
            normalized_license=c.normalized_license,
            keyframe_keys=c.keyframe_keys,
            lease_expires_at=c.lease_expires_at,  # type: ignore[arg-type]
        )
        for c in claimed_docs
        if c.lease_expires_at is not None
    ]
    return WorkerClaimResponse(
        worker_id=payload.worker_id,
        task_type="COPYRIGHT_TRIAGE",
        claimed=items,
    )


@router.post(
    "/submit",
    response_model=WorkerSubmitResponse,
    dependencies=[Depends(verify_worker_token)],
)
async def submit_worker_verdicts(
    payload: WorkerSubmitRequest,
    request: Request,
) -> WorkerSubmitResponse:
    """Submit VLM verdicts for leased candidates with trust-ceiling enforcement."""
    db: DatabaseManager = request.app.state.db
    results = []
    if payload.task_type == "TEMPORAL_GROUNDING":
        for sub in payload.grounding_submissions:
            res = await submit_grounding_result(
                db=db,
                query_id=sub.query_id,
                worker_id=payload.worker_id,
                grounding_results=sub.grounding_results,
                require_lease_owner=True,
            )
            results.append(res)
    else:
        for item in payload.results:
            res = await submit_verdict(
                db=db,
                candidate_id=item.candidate_id,
                worker_id=payload.worker_id,
                verdict=item.verdict,
                require_lease_owner=True,
            )
            results.append(res)

    processed = sum(1 for r in results if r.accepted)
    return WorkerSubmitResponse(
        worker_id=payload.worker_id,
        processed=processed,
        results=results,
    )
