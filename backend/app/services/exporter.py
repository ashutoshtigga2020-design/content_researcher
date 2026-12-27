"""Verified master clip exporter, manifest builder, and YouTube attribution packager."""

import asyncio
import logging
import re
from pathlib import Path
from urllib.parse import urlparse

import httpx

from app.core.config import Settings
from app.core.db import DatabaseManager
from app.models.candidate import VideoCandidate
from app.models.export import AttributionItem, ExportManifest
from app.models.job import SearchJob, utc_now
from app.services.lease_queue import recompute_job_counts

logger = logging.getLogger(__name__)

_SLUG_RE = re.compile(r"[^a-z0-9]+")


def build_job_slug(topic: str, job_id: str) -> str:
    """Create a deterministic filesystem-safe export folder slug for a job."""
    base = _SLUG_RE.sub("-", topic.lower().strip()).strip("-")[:40] or "export"
    return f"{base}-{job_id[:8]}"


def _safe_clip_filename(candidate: VideoCandidate) -> str:
    ext = ".mp4"
    if candidate.stream_url:
        parsed_path = urlparse(candidate.stream_url).path
        suffix = Path(parsed_path).suffix.lower()
        if suffix in (".mp4", ".webm", ".ogv", ".mov", ".mkv"):
            ext = suffix
    stem = _SLUG_RE.sub("_", f"{candidate.platform}_{candidate.source_id}".lower()).strip("_")[:60]
    return f"{stem or candidate.id[:8]}{ext}"


def format_youtube_credits(topic: str, items: list[AttributionItem]) -> str:
    """Format `youtube_credits.txt` strictly with all 4 required attribution fields per clip."""
    lines: list[str] = [
        f"ClipVault Local — YouTube Attribution Credits ({topic})",
        "=" * 60,
        "",
    ]
    for idx, item in enumerate(items, start=1):
        lines.extend(
            [
                f"[{idx}]",
                f"Title: {item.title}",
                f"Author / Creator: {item.author}",
                f"Source URL: {item.source_url}",
                f"License: {item.license}",
                "",
            ]
        )
    return "\n".join(lines).rstrip() + "\n"


async def export_verified_job(
    job_id: str,
    db: DatabaseManager,
    settings: Settings,
    *,
    client: httpx.AsyncClient | None = None,
) -> ExportManifest:
    """Download HUMAN_VERIFIED clips, write `youtube_credits.txt` + `manifest.json`."""
    job_doc = await db.search_jobs.find_one({"_id": job_id})
    if job_doc is None:
        raise KeyError(f"SearchJob {job_id} not found")
    job = SearchJob.model_validate(job_doc)

    cursor = db.video_candidates.find(
        {
            "job_ids": job_id,
            "pipeline_status": {"$in": ["HUMAN_VERIFIED", "EXPORTED"]},
        }
    )
    docs = await cursor.to_list(length=500)
    candidates = [VideoCandidate.model_validate(d) for d in docs]

    job_slug = build_job_slug(job.topic, job.id)
    export_dir = settings.resolved_exports_dir() / job_slug
    clips_dir = export_dir / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)

    close_client = client is None
    http = client or httpx.AsyncClient(follow_redirects=True, timeout=60.0)
    headers = {"User-Agent": settings.wikimedia_user_agent}

    items: list[AttributionItem] = []
    downloaded_count = 0
    failed_count = 0

    try:
        for cand in candidates:
            filename = _safe_clip_filename(cand)
            target_path = clips_dir / filename
            license_label = cand.raw_license.strip() or cand.normalized_license
            author_label = cand.uploader_name.strip() or "Unknown Creator"

            download_status: str = "downloaded"
            error_msg: str | None = None
            local_path_str: str | None = str(target_path)

            if target_path.is_file() and target_path.stat().st_size > 0:
                download_status = "skipped_existing"
                downloaded_count += 1
            elif cand.stream_url:
                try:
                    resp = await http.get(cand.stream_url, headers=headers)
                    resp.raise_for_status()
                    await asyncio.to_thread(target_path.write_bytes, resp.content)
                    download_status = "downloaded"
                    downloaded_count += 1
                except Exception as exc:
                    logger.warning(
                        "Failed downloading master clip %s (%s): %s",
                        cand.id,
                        cand.stream_url,
                        exc,
                    )
                    download_status = "failed"
                    error_msg = str(exc)
                    local_path_str = None
                    failed_count += 1
            elif settings.enable_test_connector:
                placeholder = (
                    f"ClipVault test master clip placeholder for {cand.title}\n".encode()
                )
                await asyncio.to_thread(target_path.write_bytes, placeholder)
                download_status = "downloaded"
                downloaded_count += 1
            else:
                download_status = "failed"
                error_msg = "No direct stream_url available for master download"
                local_path_str = None
                failed_count += 1

            items.append(
                AttributionItem(
                    candidate_id=cand.id,
                    title=cand.title,
                    author=author_label,
                    source_url=cand.source_url,
                    license=license_label,
                    local_file_path=local_path_str,
                    download_status=download_status,  # type: ignore[arg-type]
                    error=error_msg,
                )
            )

            await db.video_candidates.update_one(
                {"_id": cand.id},
                {"$set": {"pipeline_status": "EXPORTED", "updated_at": utc_now()}},
            )
    finally:
        if close_client:
            await http.aclose()

    credits_text = format_youtube_credits(job.topic, items)
    credits_path = export_dir / "youtube_credits.txt"
    await asyncio.to_thread(credits_path.write_text, credits_text, "utf-8")

    manifest = ExportManifest(
        job_id=job.id,
        job_slug=job_slug,
        topic=job.topic,
        export_dir=str(export_dir),
        credits_file_path=str(credits_path),
        credits_text=credits_text,
        total_verified=len(candidates),
        downloaded_count=downloaded_count,
        failed_count=failed_count,
        items=items,
    )

    manifest_path = export_dir / "manifest.json"
    await asyncio.to_thread(
        manifest_path.write_text,
        manifest.model_dump_json(indent=2),
        "utf-8",
    )

    await recompute_job_counts(db, job.id)
    return manifest


async def get_export_manifest(
    job_id: str,
    db: DatabaseManager,
    settings: Settings,
) -> ExportManifest | None:
    """Load an existing `ExportManifest` from disk if `job_id` has been exported."""
    job_doc = await db.search_jobs.find_one({"_id": job_id})
    if job_doc is None:
        return None
    job = SearchJob.model_validate(job_doc)
    job_slug = build_job_slug(job.topic, job.id)
    manifest_path = settings.resolved_exports_dir() / job_slug / "manifest.json"
    if not manifest_path.is_file():
        return None
    raw = await asyncio.to_thread(manifest_path.read_text, "utf-8")
    return ExportManifest.model_validate_json(raw)
