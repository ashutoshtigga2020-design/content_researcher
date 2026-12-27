"""Stages 1-4 discovery, legal gating, keyframe extraction, and VLM orchestration pipeline."""

import asyncio
import logging

from app.connectors.query_expander import expand_topic_queries
from app.connectors.registry import ConnectorRegistry
from app.core.config import Settings
from app.core.db import DatabaseManager
from app.core.storage import StorageBackend
from app.models.candidate import VideoCandidate
from app.models.job import JobCreateRequest, SearchJob, utc_now
from app.services.frame_extractor import extract_candidate_keyframes
from app.services.lease_queue import recompute_job_counts, upsert_candidate
from app.services.legal_gate import evaluate_candidate

logger = logging.getLogger(__name__)


async def create_search_job(
    db: DatabaseManager,
    payload: JobCreateRequest,
) -> SearchJob:
    """Create and persist a new `SearchJob` in `QUEUED` state."""
    expanded = (
        [q.strip() for q in payload.expanded_queries if q.strip()]
        if payload.expanded_queries
        else expand_topic_queries(payload.topic)
    )
    job = SearchJob(
        topic=payload.topic.strip(),
        expanded_queries=expanded or [payload.topic.strip()],
        sources=payload.sources,
        commercial_only=payload.commercial_only,
        orientation=payload.orientation,
        status="QUEUED",
    )
    await db.search_jobs.insert_one(job.model_dump(by_alias=True))
    return job


async def run_job_pipeline(
    job_id: str,
    db: DatabaseManager,
    storage: StorageBackend,
    settings: Settings,
) -> SearchJob:
    """Execute Stages 1-4 for `job_id` and update live counters in MongoDB."""
    doc = await db.search_jobs.find_one({"_id": job_id})
    if doc is None:
        raise ValueError(f"SearchJob {job_id} not found")
    job = SearchJob.model_validate(doc)

    try:
        # Stage 1: Multi-source discovery
        await db.search_jobs.update_one(
            {"_id": job_id},
            {"$set": {"status": "INGESTING", "updated_at": utc_now()}},
        )
        registry = ConnectorRegistry(settings=settings, db=db)
        raw_candidates = await registry.discover(
            queries=job.expanded_queries,
            sources=job.sources,
            orientation=job.orientation,
        )

        # Stage 2: Deterministic legal gate + idempotent upsert
        to_extract: list[VideoCandidate] = []
        for raw in raw_candidates:
            evaluated = evaluate_candidate(raw, commercial_only=job.commercial_only)
            persisted, _ = await upsert_candidate(db, evaluated, job_id=job_id)
            if persisted.pipeline_status == "NEW":
                to_extract.append(persisted)

        await recompute_job_counts(db, job_id)

        # Stage 3: Residential keyframe extraction (only for legally cleared candidates)
        await db.search_jobs.update_one(
            {"_id": job_id},
            {"$set": {"status": "EXTRACTING", "updated_at": utc_now()}},
        )

        sem = asyncio.Semaphore(3)

        async def extract_one(cand: VideoCandidate) -> None:
            async with sem:
                await db.video_candidates.update_one(
                    {"_id": cand.id},
                    {"$set": {"pipeline_status": "EXTRACTING_FRAMES", "updated_at": utc_now()}},
                )
                keys = await extract_candidate_keyframes(cand, storage, settings)
                await db.video_candidates.update_one(
                    {"_id": cand.id},
                    {
                        "$set": {
                            "keyframe_keys": keys,
                            "pipeline_status": "READY_FOR_VLM",
                            "updated_at": utc_now(),
                        }
                    },
                )

        if to_extract:
            await asyncio.gather(*(extract_one(c) for c in to_extract))

        counts = await recompute_job_counts(db, job_id)

        # Stage 4: VLM triage dispatch
        # In `colab_worker` mode, candidates remain in READY_FOR_VLM for external pull workers.
        # Inline providers (ollama_local, openai_compatible, mock_test) run when available.
        if settings.vlm_provider != "colab_worker" and counts.ready_for_vlm > 0:
            try:
                from app.services.vlm_engine import run_inline_vlm_for_job

                await run_inline_vlm_for_job(job_id, db, storage, settings)
                counts = await recompute_job_counts(db, job_id)
            except ImportError:
                logger.info("VLM engine not yet installed; leaving candidates in READY_FOR_VLM")

        final_status = (
            "AWAITING_VLM"
            if (counts.ready_for_vlm > 0 or counts.vlm_in_progress > 0)
            else "COMPLETED"
        )
        await db.search_jobs.update_one(
            {"_id": job_id},
            {"$set": {"status": final_status, "updated_at": utc_now()}},
        )
        updated = await db.search_jobs.find_one({"_id": job_id})
        return SearchJob.model_validate(updated)
    except Exception as exc:
        logger.exception("Pipeline failed for job_id=%s", job_id)
        await db.search_jobs.update_one(
            {"_id": job_id},
            {
                "$set": {
                    "status": "FAILED",
                    "error_message": str(exc),
                    "updated_at": utc_now(),
                }
            },
        )
        updated = await db.search_jobs.find_one({"_id": job_id})
        return SearchJob.model_validate(updated)
