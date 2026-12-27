"""Reels/Shorts reverse-reference screenshot tracer spawning open-archive search jobs."""

from app.core.config import Settings
from app.core.db import DatabaseManager
from app.models.export import ReferenceTraceResponse
from app.models.job import JobCreateRequest, SearchJob
from app.services.pipeline import create_search_job
from app.services.vlm_engine import analyze_reference_image


async def trace_reference_screenshot(
    *,
    image_bytes: bytes,
    filename: str,
    db: DatabaseManager,
    settings: Settings,
) -> tuple[ReferenceTraceResponse, SearchJob]:
    """Analyze a Reel/Short screenshot and create an open-archive (Wikimedia + IA) SearchJob."""
    analysis = await analyze_reference_image(
        image_bytes=image_bytes,
        settings=settings,
        filename=filename,
    )
    queries = [q.strip() for q in analysis.search_queries if q.strip()]
    if not queries:
        queries = [analysis.identified_subject]

    job_req = JobCreateRequest(
        topic=analysis.identified_subject,
        expanded_queries=queries,
        sources=["wikimedia", "internet_archive"],
        commercial_only=True,
        orientation="any",
    )
    job = await create_search_job(db, job_req)
    response = ReferenceTraceResponse(trace_analysis=analysis, job_id=job.id)
    return response, job
