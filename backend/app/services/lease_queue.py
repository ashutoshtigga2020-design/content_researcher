"""Crash-safe MongoDB lease queue, idempotent candidate upserts, and trust ceiling enforcement."""

from datetime import timedelta
from typing import Any

from pymongo import ASCENDING, ReturnDocument

from app.core.db import DatabaseManager
from app.models.candidate import (
    CandidateStatus,
    TrustTier,
    VideoCandidate,
    VLMVerdict,
    WorkerSubmitResult,
)
from app.models.job import JobCounts, utc_now
from app.models.moment import GroundingResult, MomentQuery


def resolve_post_vlm_status(
    verdict: VLMVerdict,
    uploader_trust_tier: TrustTier,
) -> CandidateStatus:
    """Apply hard Python safety invariants on top of a VLM verdict.

    Invariants:
    1. Any detected watermark/logo OR suspected AI hoax is always forced to VLM_REJECTED.
    2. Any candidate with uploader_trust_tier == "UNKNOWN" can NEVER reach VLM_APPROVED;
       an APPROVE verdict is automatically downgraded to MANUAL_REVIEW.
    """
    if verdict.detected_watermarks_or_logos or verdict.suspected_ai_hoax:
        return "VLM_REJECTED"

    if verdict.commercial_decision == "APPROVE":
        if uploader_trust_tier == "UNKNOWN":
            return "MANUAL_REVIEW"
        return "VLM_APPROVED"

    if verdict.commercial_decision == "MANUAL_REVIEW":
        return "MANUAL_REVIEW"

    return "VLM_REJECTED"


async def upsert_candidate(
    db: DatabaseManager,
    candidate: VideoCandidate,
    job_id: str,
) -> tuple[VideoCandidate, bool]:
    """Idempotently upsert a candidate by (platform, source_id) and attach `job_id`.

    Returns `(persisted_candidate, created_new)`.
    """
    doc_payload = candidate.model_dump(by_alias=True, exclude={"job_ids"})
    now = utc_now()
    doc_payload["created_at"] = doc_payload.get("created_at") or now
    doc_payload["updated_at"] = now

    persisted = await db.video_candidates.find_one_and_update(
        {"platform": candidate.platform, "source_id": candidate.source_id},
        {
            "$setOnInsert": doc_payload,
            "$addToSet": {"job_ids": job_id},
        },
        upsert=True,
        return_document=ReturnDocument.AFTER,
    )
    if persisted is None:
        raise RuntimeError("Failed to upsert video candidate")

    model = VideoCandidate.model_validate(persisted)
    created_new = model.id == candidate.id
    return model, created_new


async def claim_batch(
    db: DatabaseManager,
    worker_id: str,
    limit: int = 5,
    lease_seconds: int = 300,
) -> list[VideoCandidate]:
    """Atomically claim up to `limit` candidates ready for VLM or with expired leases."""
    claimed: list[VideoCandidate] = []
    for _ in range(limit):
        now = utc_now()
        expires_at = now + timedelta(seconds=lease_seconds)
        doc = await db.video_candidates.find_one_and_update(
            {
                "$or": [
                    {"pipeline_status": "READY_FOR_VLM"},
                    {
                        "pipeline_status": "VLM_IN_PROGRESS",
                        "lease_expires_at": {"$lte": now},
                    },
                ]
            },
            {
                "$set": {
                    "pipeline_status": "VLM_IN_PROGRESS",
                    "lease_owner": worker_id,
                    "lease_expires_at": expires_at,
                    "updated_at": now,
                }
            },
            sort=[("created_at", ASCENDING)],
            return_document=ReturnDocument.AFTER,
        )
        if doc is None:
            break
        claimed.append(VideoCandidate.model_validate(doc))

    job_ids = {jid for item in claimed for jid in item.job_ids}
    for job_id in job_ids:
        await recompute_job_counts(db, job_id)

    return claimed


async def heartbeat_lease(
    db: DatabaseManager,
    candidate_id: str,
    worker_id: str,
    lease_seconds: int = 300,
) -> bool:
    """Extend an active lease owned by `worker_id`. Returns True if extended."""
    now = utc_now()
    expires_at = now + timedelta(seconds=lease_seconds)
    result = await db.video_candidates.update_one(
        {
            "_id": candidate_id,
            "pipeline_status": "VLM_IN_PROGRESS",
            "lease_owner": worker_id,
        },
        {
            "$set": {
                "lease_expires_at": expires_at,
                "updated_at": now,
            }
        },
    )
    return result.modified_count == 1


async def submit_verdict(
    db: DatabaseManager,
    candidate_id: str,
    worker_id: str,
    verdict: VLMVerdict,
    *,
    require_lease_owner: bool = True,
) -> WorkerSubmitResult:
    """Persist a VLM verdict, enforce hard trust/watermark rules, and release the lease."""
    doc = await db.video_candidates.find_one({"_id": candidate_id})
    if doc is None:
        return WorkerSubmitResult(
            candidate_id=candidate_id,
            accepted=False,
            error="Candidate not found",
        )

    candidate = VideoCandidate.model_validate(doc)
    if require_lease_owner and (
        candidate.pipeline_status != "VLM_IN_PROGRESS"
        or candidate.lease_owner != worker_id
    ):
        return WorkerSubmitResult(
            candidate_id=candidate_id,
            accepted=False,
            error="Candidate lease is not held by this worker",
        )

    final_status = resolve_post_vlm_status(verdict, candidate.uploader_trust_tier)
    now = utc_now()

    update_filter: dict[str, Any] = {"_id": candidate_id}
    if require_lease_owner:
        update_filter["pipeline_status"] = "VLM_IN_PROGRESS"
        update_filter["lease_owner"] = worker_id

    res = await db.video_candidates.update_one(
        update_filter,
        {
            "$set": {
                "pipeline_status": final_status,
                "vlm_verdict": verdict.model_dump(),
                "lease_owner": None,
                "lease_expires_at": None,
                "updated_at": now,
            }
        },
    )
    if res.modified_count != 1:
        return WorkerSubmitResult(
            candidate_id=candidate_id,
            accepted=False,
            error="Lease lost before verdict could be committed",
        )

    for job_id in candidate.job_ids:
        await recompute_job_counts(db, job_id)

    return WorkerSubmitResult(
        candidate_id=candidate_id,
        accepted=True,
        final_status=final_status,
    )


async def recompute_job_counts(db: DatabaseManager, job_id: str) -> JobCounts:
    """Recompute pipeline counters for `job_id` from `video_candidates`."""
    pipeline = [
        {"$match": {"job_ids": job_id}},
        {"$group": {"_id": "$pipeline_status", "count": {"$sum": 1}}},
    ]
    status_counts: dict[str, int] = {}
    cursor = await db.video_candidates.aggregate(pipeline)
    async for row in cursor:
        status_counts[str(row["_id"])] = int(row["count"])

    total = sum(status_counts.values())
    counts = JobCounts(
        discovered=total,
        rule_rejected=status_counts.get("RULE_REJECTED", 0),
        ready_for_vlm=status_counts.get("READY_FOR_VLM", 0),
        vlm_in_progress=status_counts.get("VLM_IN_PROGRESS", 0),
        vlm_approved=status_counts.get("VLM_APPROVED", 0),
        manual_review=status_counts.get("MANUAL_REVIEW", 0),
        vlm_rejected=status_counts.get("VLM_REJECTED", 0),
        human_verified=status_counts.get("HUMAN_VERIFIED", 0),
        exported=status_counts.get("EXPORTED", 0),
    )

    update_fields: dict[str, Any] = {
        "counts": counts.model_dump(),
        "updated_at": utc_now(),
    }

    job_doc = await db.search_jobs.find_one({"_id": job_id}, {"status": 1})
    if (
        job_doc is not None
        and job_doc.get("status") == "AWAITING_VLM"
        and counts.ready_for_vlm == 0
        and counts.vlm_in_progress == 0
    ):
        update_fields["status"] = "COMPLETED"

    await db.search_jobs.update_one({"_id": job_id}, {"$set": update_fields})
    return counts


async def claim_grounding_batch(
    db: DatabaseManager,
    worker_id: str,
    limit: int = 3,
    lease_seconds: int = 300,
) -> list[MomentQuery]:
    """Atomically claim up to `limit` temporal grounding queries with 5-minute lease."""
    claimed: list[MomentQuery] = []
    for _ in range(limit):
        now = utc_now()
        expires_at = now + timedelta(seconds=lease_seconds)
        doc = await db.moment_queries.find_one_and_update(
            {
                "$or": [
                    {"pipeline_status": "READY_FOR_GROUNDING"},
                    {
                        "pipeline_status": "GROUNDING_IN_PROGRESS",
                        "lease_expires_at": {"$lte": now},
                    },
                ]
            },
            {
                "$set": {
                    "pipeline_status": "GROUNDING_IN_PROGRESS",
                    "lease_owner": worker_id,
                    "lease_expires_at": expires_at,
                    "updated_at": now,
                }
            },
            sort=[("created_at", ASCENDING)],
            return_document=ReturnDocument.AFTER,
        )
        if doc is None:
            break
        claimed.append(MomentQuery.model_validate(doc))
    return claimed


async def submit_grounding_result(
    db: DatabaseManager,
    query_id: str,
    worker_id: str,
    grounding_results: list[GroundingResult],
    *,
    require_lease_owner: bool = True,
) -> WorkerSubmitResult:
    """Persist verified temporal grounding moments, merge overlaps, and release lease."""
    from app.services.moment_retriever import merge_overlapping_moments

    doc = await db.moment_queries.find_one({"_id": query_id})
    if doc is None:
        return WorkerSubmitResult(
            candidate_id=query_id,
            accepted=False,
            error="MomentQuery not found",
        )

    m_query = MomentQuery.model_validate(doc)
    if require_lease_owner and (
        m_query.pipeline_status != "GROUNDING_IN_PROGRESS"
        or m_query.lease_owner != worker_id
    ):
        return WorkerSubmitResult(
            candidate_id=query_id,
            accepted=False,
            error="Grounding lease is not held by this worker",
        )

    all_moments = [m for gr in grounding_results for m in gr.moments]
    merged = merge_overlapping_moments(all_moments)
    now = utc_now()

    update_filter: dict[str, Any] = {"_id": query_id}
    if require_lease_owner:
        update_filter["pipeline_status"] = "GROUNDING_IN_PROGRESS"
        update_filter["lease_owner"] = worker_id

    res = await db.moment_queries.update_one(
        update_filter,
        {
            "$set": {
                "pipeline_status": "COMPLETED",
                "matched_moments": [m.model_dump() for m in merged],
                "lease_owner": None,
                "lease_expires_at": None,
                "updated_at": now,
            }
        },
    )
    if res.modified_count != 1:
        return WorkerSubmitResult(
            candidate_id=query_id,
            accepted=False,
            error="Grounding lease lost before submission",
        )

    return WorkerSubmitResult(
        candidate_id=query_id,
        accepted=True,
        final_status="COMPLETED",
    )
