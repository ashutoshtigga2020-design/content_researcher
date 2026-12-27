"""Async ffmpeg sub-clip cutter saving verified moments and moments_manifest.json."""

import asyncio
import json
import re
from pathlib import Path

from app.core.config import Settings
from app.core.db import DatabaseManager
from app.models.job import utc_now
from app.models.moment import (
    CutClipItem,
    CutClipsResponse,
    ExportedClip,
    IndexedVideo,
    MomentQuery,
)
from app.services.frame_extractor import resolve_binary
from app.services.video_indexer import probe_video_metadata

_SLUG_RE = re.compile(r"[^a-z0-9]+")


def _slugify(value: str, fallback: str) -> str:
    cleaned = _SLUG_RE.sub("-", value.lower().strip()).strip("-")[:40]
    return cleaned or fallback


async def cut_moment_clips(
    *,
    query_id: str,
    clips: list[CutClipItem],
    db: DatabaseManager,
    settings: Settings,
) -> CutClipsResponse:
    """Cut requested intervals via ffmpeg and write `moments_manifest.json`."""
    ffmpeg_bin = resolve_binary("ffmpeg")
    if not ffmpeg_bin:
        raise RuntimeError("ffmpeg binary is not available on PATH")

    query_doc = await db.moment_queries.find_one({"_id": query_id})
    if query_doc is None:
        raise KeyError(f"MomentQuery {query_id} not found")
    m_query = MomentQuery.model_validate(query_doc)

    video_doc = await db.indexed_videos.find_one({"_id": m_query.video_id})
    if video_doc is None:
        raise KeyError(f"IndexedVideo {m_query.video_id} not found")
    video = IndexedVideo.model_validate(video_doc)

    src_path = Path(video.file_path)
    if not src_path.is_file():
        raise FileNotFoundError(f"Source video file missing: {video.file_path}")

    video_slug = f"{_slugify(video.title, 'video')}-{video.id[:8]}"
    export_dir = settings.resolved_exports_dir() / video_slug / "moments"
    export_dir.mkdir(parents=True, exist_ok=True)

    exported: list[ExportedClip] = []
    for idx, item in enumerate(clips, start=1):
        actual_start = round(max(0.0, item.start_sec - item.pad_sec), 3)
        max_bound = video.duration_sec if video.duration_sec > 0 else item.end_sec + item.pad_sec
        actual_end = round(min(max_bound, item.end_sec + item.pad_sec), 3)
        if actual_end <= actual_start:
            actual_end = round(min(max_bound, actual_start + 1.0), 3)

        safe_label = _slugify(item.label, f"moment-{idx}")
        out_name = f"{idx:02d}_{safe_label}_{actual_start:.1f}s_{actual_end:.1f}s.mp4"
        out_path = export_dir / out_name

        proc = await asyncio.create_subprocess_exec(
            ffmpeg_bin,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-ss",
            f"{actual_start:.3f}",
            "-to",
            f"{actual_end:.3f}",
            "-i",
            str(src_path),
            "-c:v",
            "libx264",
            "-crf",
            "18",
            "-c:a",
            "aac",
            "-movflags",
            "+faststart",
            str(out_path),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        _, stderr = await asyncio.wait_for(proc.communicate(), timeout=120.0)
        if proc.returncode != 0 or not out_path.is_file():
            raise RuntimeError(
                f"ffmpeg cut failed for {item.label}: {stderr.decode('utf-8', errors='ignore')}"
            )

        probed_dur, _, _ = await probe_video_metadata(str(out_path))
        exported.append(
            ExportedClip(
                label=item.label,
                start_sec=item.start_sec,
                end_sec=item.end_sec,
                pad_sec=item.pad_sec,
                actual_start_sec=actual_start,
                actual_end_sec=actual_end,
                duration_sec=round(probed_dur, 3),
                file_path=str(out_path),
            )
        )

    all_exported = [*m_query.exported_clips, *exported]
    await db.moment_queries.update_one(
        {"_id": query_id},
        {
            "$set": {
                "exported_clips": [c.model_dump() for c in all_exported],
                "updated_at": utc_now(),
            }
        },
    )

    manifest_path = export_dir / "moments_manifest.json"
    manifest_payload = {
        "query_id": query_id,
        "video_id": video.id,
        "video_title": video.title,
        "query_text": m_query.query_text,
        "export_dir": str(export_dir),
        "exported_clips": [c.model_dump(mode="json") for c in all_exported],
    }
    await asyncio.to_thread(
        manifest_path.write_text,
        json.dumps(manifest_payload, indent=2),
        "utf-8",
    )

    return CutClipsResponse(
        query_id=query_id,
        video_id=video.id,
        export_dir=str(export_dir),
        manifest_path=str(manifest_path),
        exported_clips=exported,
    )
