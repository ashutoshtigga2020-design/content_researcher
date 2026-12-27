"""REST API endpoints for Temporal Video Grounding & Moment Finder (Phase 8)."""

import asyncio
import mimetypes
from pathlib import Path
from uuid import uuid4

import httpx
from fastapi import APIRouter, BackgroundTasks, HTTPException, Query, Request, status
from fastapi.responses import FileResponse
from pymongo import DESCENDING
from starlette.datastructures import UploadFile as StarletteUploadFile

from app.core.config import Settings
from app.core.db import DatabaseManager
from app.core.storage import StorageBackend
from app.models.candidate import VideoCandidate
from app.models.moment import (
    CandidateIndexRequest,
    CutClipsRequest,
    CutClipsResponse,
    IndexedVideo,
    MomentQuery,
    MomentSearchRequest,
)
from app.services.clip_cutter import cut_moment_clips
from app.services.moment_retriever import run_moment_search
from app.services.video_indexer import index_video_file

router = APIRouter(prefix="/moments", tags=["moments"])

ALLOWED_VIDEO_EXTENSIONS = {".mp4", ".mkv", ".mov", ".webm", ".avi"}


async def _prepare_candidate_video_file(
    candidate: VideoCandidate,
    target_path: Path,
    settings: Settings,
) -> Path:
    """Resolve or download a verified ClipVault candidate's video file for local indexing."""
    if candidate.stream_url:
        headers = {"User-Agent": settings.wikimedia_user_agent}
        async with httpx.AsyncClient(follow_redirects=True, timeout=120.0) as client:
            resp = await client.get(candidate.stream_url, headers=headers)
            resp.raise_for_status()
            await asyncio.to_thread(target_path.write_bytes, resp.content)
        return target_path

    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail="Selected candidate does not have a direct stream_url to index",
    )


@router.post(
    "/videos/index",
    response_model=IndexedVideo,
    status_code=status.HTTP_201_CREATED,
)
async def index_video_endpoint(
    background_tasks: BackgroundTasks,
    request: Request,
) -> IndexedVideo:
    """Index a local uploaded video (multipart) OR an existing ClipVault candidate (JSON)."""
    db: DatabaseManager = request.app.state.db
    settings: Settings = request.app.state.settings
    content_type = (request.headers.get("content-type") or "").lower()

    uploads_dir = settings.resolved_local_data_dir() / "uploads"
    uploads_dir.mkdir(parents=True, exist_ok=True)
    video_id = str(uuid4())

    if "multipart/form-data" in content_type:
        form = await request.form()
        upload = form.get("file")
        if not isinstance(upload, StarletteUploadFile):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Multipart upload must include a `file` field",
            )
        filename = upload.filename or "upload.mp4"
        suffix = Path(filename).suffix.lower() or ".mp4"
        if suffix not in ALLOWED_VIDEO_EXTENSIONS:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Unsupported video format: {suffix}",
            )
        raw_bytes = await upload.read()
        if not raw_bytes:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Uploaded video file is empty",
            )
        dest = uploads_dir / f"{video_id}{suffix}"
        await asyncio.to_thread(dest.write_bytes, raw_bytes)

        raw_title = form.get("title")
        title = (
            str(raw_title).strip()
            if isinstance(raw_title, str) and raw_title.strip()
            else Path(filename).stem
        )
        video = IndexedVideo(
            _id=video_id,
            title=title,
            source_type="local_upload",
            file_path=str(dest),
            fps_indexed=settings.moment_index_fps,
            index_status="PENDING",
        )
    else:
        body = await request.json()
        payload = CandidateIndexRequest.model_validate(body)
        cand_doc = await db.video_candidates.find_one({"_id": payload.candidate_id})
        if cand_doc is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Candidate not found",
            )
        candidate = VideoCandidate.model_validate(cand_doc)
        dest = uploads_dir / f"{video_id}.mp4"
        await _prepare_candidate_video_file(candidate, dest, settings)
        video = IndexedVideo(
            _id=video_id,
            title=(payload.title or candidate.title).strip(),
            source_type="candidate",
            candidate_id=candidate.id,
            file_path=str(dest),
            fps_indexed=settings.moment_index_fps,
            index_status="PENDING",
        )

    await db.indexed_videos.insert_one(video.model_dump(by_alias=True))
    background_tasks.add_task(index_video_file, video.id, db, settings)
    return video


@router.get("/videos", response_model=list[IndexedVideo])
async def list_indexed_videos(
    request: Request,
    limit: int = Query(default=50, ge=1, le=200),
) -> list[IndexedVideo]:
    """List all indexed videos newest first."""
    db: DatabaseManager = request.app.state.db
    cursor = db.indexed_videos.find({}).sort("created_at", DESCENDING).limit(limit)
    docs = await cursor.to_list(length=limit)
    return [IndexedVideo.model_validate(d) for d in docs]


@router.get("/videos/{video_id}", response_model=IndexedVideo)
async def get_indexed_video(video_id: str, request: Request) -> IndexedVideo:
    """Retrieve a single indexed video document."""
    db: DatabaseManager = request.app.state.db
    doc = await db.indexed_videos.find_one({"_id": video_id})
    if doc is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Indexed video not found",
        )
    return IndexedVideo.model_validate(doc)


@router.get("/videos/{video_id}/stream")
async def stream_indexed_video(video_id: str, request: Request) -> FileResponse:
    """Serve indexed video file via Starlette FileResponse (supports HTTP Range seeking)."""
    db: DatabaseManager = request.app.state.db
    doc = await db.indexed_videos.find_one({"_id": video_id})
    if doc is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Indexed video not found",
        )
    video = IndexedVideo.model_validate(doc)
    path = Path(video.file_path)
    if not path.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Video file missing on disk",
        )
    media_type, _ = mimetypes.guess_type(str(path))
    return FileResponse(path=str(path), media_type=media_type or "video/mp4")


@router.post(
    "/videos/{video_id}/search",
    response_model=MomentQuery,
    status_code=status.HTTP_201_CREATED,
)
async def search_video_moments(
    video_id: str,
    payload: MomentSearchRequest,
    request: Request,
) -> MomentQuery:
    """Run Stage 2 coarse retrieval + Stage 3 VLM grounding (or Colab queue) on an indexed video."""
    db: DatabaseManager = request.app.state.db
    storage: StorageBackend = request.app.state.storage
    settings: Settings = request.app.state.settings
    try:
        return await run_moment_search(
            video_id=video_id,
            payload=payload,
            db=db,
            storage=storage,
            settings=settings,
        )
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.get("/videos/{video_id}/queries", response_model=list[MomentQuery])
async def list_video_queries(
    video_id: str,
    request: Request,
    limit: int = Query(default=30, ge=1, le=100),
) -> list[MomentQuery]:
    """List past moment search queries for an indexed video."""
    db: DatabaseManager = request.app.state.db
    cursor = (
        db.moment_queries.find({"video_id": video_id})
        .sort("created_at", DESCENDING)
        .limit(limit)
    )
    docs = await cursor.to_list(length=limit)
    return [MomentQuery.model_validate(d) for d in docs]


@router.get("/queries/{query_id}", response_model=MomentQuery)
async def get_moment_query(query_id: str, request: Request) -> MomentQuery:
    """Retrieve a single moment query and its grounded moments."""
    db: DatabaseManager = request.app.state.db
    doc = await db.moment_queries.find_one({"_id": query_id})
    if doc is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Moment query not found",
        )
    return MomentQuery.model_validate(doc)


@router.post(
    "/queries/{query_id}/cut",
    response_model=CutClipsResponse,
    status_code=status.HTTP_201_CREATED,
)
async def cut_query_clips(
    query_id: str,
    payload: CutClipsRequest,
    request: Request,
) -> CutClipsResponse:
    """Cut selected sub-clips via ffmpeg and write `moments_manifest.json`."""
    db: DatabaseManager = request.app.state.db
    settings: Settings = request.app.state.settings
    try:
        return await cut_moment_clips(
            query_id=query_id,
            clips=payload.clips,
            db=db,
            settings=settings,
        )
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
