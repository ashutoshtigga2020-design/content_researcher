"""Search job Pydantic v2 models."""

from datetime import UTC, datetime
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

SourcePlatform = Literal[
    "wikimedia",
    "internet_archive",
    "youtube_cc",
    "pexels",
    "pixabay",
]

Orientation = Literal["any", "landscape", "vertical"]

JobStatus = Literal[
    "QUEUED",
    "INGESTING",
    "EXTRACTING",
    "AWAITING_VLM",
    "COMPLETED",
    "FAILED",
]


def utc_now() -> datetime:
    """Return current timezone-aware UTC timestamp."""
    return datetime.now(UTC)


class JobCounts(BaseModel):
    """Aggregate pipeline stage counters for a search job."""

    discovered: int = 0
    rule_rejected: int = 0
    ready_for_vlm: int = 0
    vlm_in_progress: int = 0
    vlm_approved: int = 0
    manual_review: int = 0
    vlm_rejected: int = 0
    human_verified: int = 0
    exported: int = 0


class JobCreateRequest(BaseModel):
    """Request payload for creating a new footage discovery job."""

    topic: str = Field(min_length=1, max_length=200)
    expanded_queries: list[str] | None = None
    sources: list[SourcePlatform] = Field(
        default_factory=lambda: ["wikimedia", "internet_archive", "youtube_cc", "pexels", "pixabay"]
    )
    commercial_only: bool = True
    orientation: Orientation = "any"


class SearchJob(BaseModel):
    """MongoDB `search_jobs` document model."""

    model_config = ConfigDict(populate_by_name=True)

    id: str = Field(default_factory=lambda: str(uuid4()), alias="_id")
    topic: str
    expanded_queries: list[str] = Field(default_factory=list)
    sources: list[SourcePlatform] = Field(default_factory=list)
    commercial_only: bool = True
    orientation: Orientation = "any"
    status: JobStatus = "QUEUED"
    counts: JobCounts = Field(default_factory=JobCounts)
    error_message: str | None = None
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)
