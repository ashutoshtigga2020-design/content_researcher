"""Search jobs REST API endpoints."""

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query, Request, status
from pymongo import DESCENDING

from app.connectors.query_expander import expand_topic_queries
from app.core.config import Settings
from app.core.db import DatabaseManager
from app.core.storage import StorageBackend
from app.models.job import JobCreateRequest, SearchJob
from app.services.pipeline import create_search_job, run_job_pipeline

router = APIRouter(prefix="/jobs", tags=["jobs"])


@router.get("/expand-preview")
async def expand_preview(topic: str = Query(min_length=1, max_length=200)) -> dict[str, list[str]]:
    """Return expanded scientific/archival query chips for SearchLauncher preview."""
    return {"expanded_queries": expand_topic_queries(topic)}


@router.post("", response_model=SearchJob, status_code=status.HTTP_201_CREATED)
async def create_job(
    payload: JobCreateRequest,
    background_tasks: BackgroundTasks,
    request: Request,
) -> SearchJob:
    """Create a search job and launch its asynchronous discovery/extraction pipeline."""
    db: DatabaseManager = request.app.state.db
    storage: StorageBackend = request.app.state.storage
    settings: Settings = request.app.state.settings

    job = await create_search_job(db, payload)
    background_tasks.add_task(run_job_pipeline, job.id, db, storage, settings)
    return job


@router.get("", response_model=list[SearchJob])
async def list_jobs(
    request: Request,
    limit: int = Query(default=25, ge=1, le=100),
) -> list[SearchJob]:
    """List recent search jobs newest first."""
    db: DatabaseManager = request.app.state.db
    cursor = db.search_jobs.find({}).sort("created_at", DESCENDING).limit(limit)
    docs = await cursor.to_list(length=limit)
    return [SearchJob.model_validate(d) for d in docs]


@router.get("/{job_id}", response_model=SearchJob)
async def get_job(job_id: str, request: Request) -> SearchJob:
    """Retrieve a single search job with live pipeline counts."""
    db: DatabaseManager = request.app.state.db
    doc = await db.search_jobs.find_one({"_id": job_id})
    if doc is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
    return SearchJob.model_validate(doc)
