"""Video candidate, VLM verdict, review, and worker queue Pydantic v2 models."""

from datetime import datetime
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from app.models.job import SourcePlatform, utc_now
from app.models.moment import WorkerGroundingClaimItem, WorkerGroundingSubmission

WorkerTaskType = Literal["COPYRIGHT_TRIAGE", "TEMPORAL_GROUNDING"]

TrustTier = Literal["INSTITUTIONAL", "VERIFIED_STOCK", "UNKNOWN"]

NormalizedLicense = Literal[
    "PUBLIC_DOMAIN",
    "CC_BY",
    "CC0",
    "ROYALTY_FREE",
    "RESTRICTED",
    "UNKNOWN",
]

CandidateStatus = Literal[
    "NEW",
    "RULE_REJECTED",
    "EXTRACTING_FRAMES",
    "READY_FOR_VLM",
    "VLM_IN_PROGRESS",
    "VLM_APPROVED",
    "MANUAL_REVIEW",
    "VLM_REJECTED",
    "HUMAN_VERIFIED",
    "HUMAN_REJECTED",
    "EXPORTED",
]

VisualStyle = Literal[
    "archival_real",
    "modern_real",
    "3d_or_ai_render",
    "slideshow_or_talking_head",
]

CommercialDecision = Literal["APPROVE", "MANUAL_REVIEW", "REJECT"]


class VLMVerdict(BaseModel):
    """Strict structured verdict returned by the VLM triage engine."""

    topic_match_score: int = Field(ge=1, le=10)
    visual_style: VisualStyle
    detected_watermarks_or_logos: list[str] = Field(default_factory=list)
    suspected_ai_hoax: bool
    uploader_looks_legitimate: bool
    commercial_decision: CommercialDecision
    reason: str = Field(min_length=1)


class VideoCandidate(BaseModel):
    """MongoDB `video_candidates` document model."""

    model_config = ConfigDict(populate_by_name=True)

    id: str = Field(default_factory=lambda: str(uuid4()), alias="_id")
    job_ids: list[str] = Field(default_factory=list)
    platform: SourcePlatform
    source_id: str
    source_url: str
    stream_url: str | None = None
    thumbnail_url: str | None = None
    title: str
    description: str = ""
    uploader_name: str = ""
    uploader_url: str | None = None
    uploader_trust_tier: TrustTier = "UNKNOWN"
    raw_license: str = ""
    normalized_license: NormalizedLicense = "UNKNOWN"
    duration_sec: float | None = None
    width: int | None = None
    height: int | None = None
    keyframe_keys: list[str] = Field(default_factory=list)
    pipeline_status: CandidateStatus = "NEW"
    rejection_reason: str | None = None
    lease_owner: str | None = None
    lease_expires_at: datetime | None = None
    vlm_verdict: VLMVerdict | None = None
    human_notes: str | None = None
    attribution_text: str = ""
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)


class ReviewUpdate(BaseModel):
    """Human review action payload from Review Studio."""

    decision: Literal["HUMAN_VERIFIED", "HUMAN_REJECTED"]
    human_notes: str | None = None


class WorkerClaimRequest(BaseModel):
    """Worker batch claim request payload."""

    worker_id: str = Field(min_length=1, max_length=128)
    task_type: WorkerTaskType = "COPYRIGHT_TRIAGE"
    limit: int = Field(default=5, ge=1, le=50)
    lease_seconds: int | None = Field(default=None, ge=10, le=3600)


class WorkerClaimItem(BaseModel):
    """Candidate lease payload handed to a VLM worker."""

    candidate_id: str
    job_ids: list[str]
    platform: SourcePlatform
    title: str
    description: str
    uploader_name: str
    uploader_trust_tier: TrustTier
    normalized_license: NormalizedLicense
    keyframe_keys: list[str]
    lease_expires_at: datetime


class WorkerClaimResponse(BaseModel):
    """Batch of leased tasks returned to a VLM worker."""

    worker_id: str
    task_type: WorkerTaskType = "COPYRIGHT_TRIAGE"
    claimed: list[WorkerClaimItem] = Field(default_factory=list)
    grounding_tasks: list[WorkerGroundingClaimItem] = Field(default_factory=list)


class WorkerVerdictSubmission(BaseModel):
    """Single verdict item submitted by a VLM worker."""

    candidate_id: str
    verdict: VLMVerdict


class WorkerSubmitRequest(BaseModel):
    """Batch verdict or grounding submission from a VLM worker."""

    worker_id: str = Field(min_length=1, max_length=128)
    task_type: WorkerTaskType = "COPYRIGHT_TRIAGE"
    results: list[WorkerVerdictSubmission] = Field(default_factory=list)
    grounding_submissions: list[WorkerGroundingSubmission] = Field(default_factory=list)


class WorkerSubmitResult(BaseModel):
    """Per-item submission outcome."""

    candidate_id: str
    accepted: bool
    final_status: str | None = None
    error: str | None = None


class WorkerSubmitResponse(BaseModel):
    """Aggregated submission response returned to a VLM worker."""

    worker_id: str
    processed: int
    results: list[WorkerSubmitResult]
