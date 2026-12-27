"""Export manifest, attribution, and reference trace Pydantic v2 models."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.models.job import utc_now


class AttributionItem(BaseModel):
    """Attribution & download record for a single exported clip."""

    candidate_id: str
    title: str
    author: str
    source_url: str
    license: str
    local_file_path: str | None = None
    download_status: Literal["downloaded", "skipped_existing", "failed"] = "downloaded"
    error: str | None = None


class ExportManifest(BaseModel):
    """Export bundle summary persisted as `manifest.json`."""

    job_id: str
    job_slug: str
    topic: str
    export_dir: str
    credits_file_path: str
    credits_text: str
    total_verified: int
    downloaded_count: int
    failed_count: int
    items: list[AttributionItem] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utc_now)


class TraceAnalysis(BaseModel):
    """Structured VLM analysis extracted from a Reel/Short reference screenshot."""

    identified_subject: str
    scientific_or_alt_names: list[str] = Field(default_factory=list)
    estimated_era: str = "unknown"
    search_queries: list[str] = Field(default_factory=list)


class ReferenceTraceResponse(BaseModel):
    """Response returned by `POST /api/v1/reference/trace`."""

    trace_analysis: TraceAnalysis
    job_id: str
