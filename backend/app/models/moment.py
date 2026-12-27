"""Pydantic v2 models for Temporal Video Grounding & Moment Finder (Phase 8)."""

from datetime import datetime
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from app.models.job import utc_now

VideoSourceType = Literal["local_upload", "candidate"]
IndexStatus = Literal["PENDING", "INDEXING", "READY", "FAILED"]
BooleanMode = Literal["SINGLE", "AND", "OR"]
SearchBooleanModeInput = Literal["AUTO", "SINGLE", "AND", "OR"]
MomentPipelineStatus = Literal[
    "RETRIEVING",
    "READY_FOR_GROUNDING",
    "GROUNDING_IN_PROGRESS",
    "COMPLETED",
    "FAILED",
]


class TranscriptSegment(BaseModel):
    """Timestamped audio transcript segment produced by optional Whisper indexing."""

    start_sec: float = Field(ge=0.0)
    end_sec: float = Field(ge=0.0)
    text: str


class IndexedVideo(BaseModel):
    """MongoDB `indexed_videos` document model."""

    model_config = ConfigDict(populate_by_name=True)

    id: str = Field(default_factory=lambda: str(uuid4()), alias="_id")
    title: str
    source_type: VideoSourceType
    candidate_id: str | None = None
    file_path: str
    duration_sec: float = 0.0
    width: int | None = None
    height: int | None = None
    fps_indexed: float = 1.0
    frame_count: int = 0
    faiss_index_path: str | None = None
    transcript_segments: list[TranscriptSegment] = Field(default_factory=list)
    index_status: IndexStatus = "PENDING"
    error_message: str | None = None
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)


class CoarseWindow(BaseModel):
    """Shortlisted temporal window from Stage 2 coarse retrieval."""

    window_id: str = Field(default_factory=lambda: str(uuid4())[:8])
    start_sec: float = Field(ge=0.0)
    end_sec: float = Field(ge=0.0)
    peak_score: float = 0.0
    dense_frame_keys: list[str] = Field(default_factory=list)
    dense_frame_timestamps: list[float] = Field(default_factory=list)


class MatchedMoment(BaseModel):
    """Verified temporal interval returned by Stage 3 VLM grounding."""

    start_sec: float = Field(ge=0.0)
    end_sec: float = Field(ge=0.0)
    confidence: float = Field(ge=0.0, le=1.0)
    action_verified: bool
    description: str = Field(min_length=1)


class GroundingResult(BaseModel):
    """Strict structured VLM output for a single coarse temporal window."""

    query: str
    window_start_sec: float = Field(ge=0.0)
    window_end_sec: float = Field(ge=0.0)
    moments: list[MatchedMoment] = Field(default_factory=list)


class ExportedClip(BaseModel):
    """Record of an ffmpeg-cut sub-clip exported from a moment query."""

    label: str
    start_sec: float = Field(ge=0.0)
    end_sec: float = Field(ge=0.0)
    pad_sec: float = Field(default=0.5, ge=0.0)
    actual_start_sec: float = Field(ge=0.0)
    actual_end_sec: float = Field(ge=0.0)
    duration_sec: float = Field(ge=0.0)
    file_path: str
    created_at: datetime = Field(default_factory=utc_now)


class MomentQuery(BaseModel):
    """MongoDB `moment_queries` document model."""

    model_config = ConfigDict(populate_by_name=True)

    id: str = Field(default_factory=lambda: str(uuid4()), alias="_id")
    video_id: str
    query_text: str
    sub_queries: list[str] = Field(default_factory=list)
    boolean_mode: BooleanMode = "SINGLE"
    coarse_windows: list[CoarseWindow] = Field(default_factory=list)
    pipeline_status: MomentPipelineStatus = "RETRIEVING"
    lease_owner: str | None = None
    lease_expires_at: datetime | None = None
    matched_moments: list[MatchedMoment] = Field(default_factory=list)
    exported_clips: list[ExportedClip] = Field(default_factory=list)
    error_message: str | None = None
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)


class CandidateIndexRequest(BaseModel):
    """JSON body for indexing an existing verified ClipVault candidate."""

    candidate_id: str = Field(min_length=1)
    title: str | None = None


class MomentSearchRequest(BaseModel):
    """Request payload for searching moments inside an indexed video."""

    query_text: str = Field(min_length=1, max_length=300)
    boolean_mode: SearchBooleanModeInput = "AUTO"
    force_full_scan: bool = False
    top_k_windows: int = Field(default=3, ge=1, le=5)


class CutClipItem(BaseModel):
    """Single requested sub-clip cut interval."""

    start_sec: float = Field(ge=0.0)
    end_sec: float = Field(ge=0.0)
    label: str = Field(default="moment", min_length=1, max_length=100)
    pad_sec: float = Field(default=0.5, ge=0.0, le=10.0)


class CutClipsRequest(BaseModel):
    """Request payload for cutting one or more moments from a video."""

    clips: list[CutClipItem] = Field(min_length=1)


class CutClipsResponse(BaseModel):
    """Response returned after cutting sub-clips via ffmpeg."""

    query_id: str
    video_id: str
    export_dir: str
    manifest_path: str
    exported_clips: list[ExportedClip]


class WorkerGroundingClaimItem(BaseModel):
    """Temporal grounding lease payload handed to a VLM worker."""

    query_id: str
    video_id: str
    query_text: str
    sub_queries: list[str]
    boolean_mode: BooleanMode
    coarse_windows: list[CoarseWindow]
    lease_expires_at: datetime


class WorkerGroundingSubmission(BaseModel):
    """Single grounding submission for a leased `moment_queries` document."""

    query_id: str
    grounding_results: list[GroundingResult]
