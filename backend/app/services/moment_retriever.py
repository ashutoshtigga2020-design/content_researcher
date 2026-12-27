"""Stage 2 coarse window retrieval (FAISS + boolean fusion + smoothing + NMS) & Stage 3 dispatch."""

import asyncio
import logging
import re
import tempfile
from pathlib import Path

import faiss
import numpy as np

from app.core.config import Settings
from app.core.db import DatabaseManager
from app.core.storage import StorageBackend
from app.models.job import utc_now
from app.models.moment import (
    BooleanMode,
    CoarseWindow,
    IndexedVideo,
    MatchedMoment,
    MomentQuery,
    MomentSearchRequest,
    SearchBooleanModeInput,
)
from app.services.frame_extractor import resolve_binary
from app.services.video_indexer import get_embedder

logger = logging.getLogger(__name__)

_AND_SPLIT_RE = re.compile(r"\s+(?:AND|and|then)\s+")
_OR_SPLIT_RE = re.compile(r"\s+(?:OR|or)\s+")


def parse_boolean_query(
    query_text: str,
    mode: SearchBooleanModeInput = "AUTO",
) -> tuple[list[str], BooleanMode]:
    """Parse a natural-language query into `(sub_queries, resolved_boolean_mode)`."""
    cleaned = " ".join(query_text.strip().split())
    if not cleaned:
        return [], "SINGLE"

    if mode == "SINGLE":
        return [cleaned], "SINGLE"

    if mode == "AND":
        parts = [p.strip() for p in _AND_SPLIT_RE.split(cleaned) if p.strip()]
        if len(parts) == 1 and "," in cleaned:
            parts = [p.strip() for p in cleaned.split(",") if p.strip()]
        return (parts, "AND") if len(parts) > 1 else ([cleaned], "SINGLE")

    if mode == "OR":
        parts = [p.strip() for p in _OR_SPLIT_RE.split(cleaned) if p.strip()]
        if len(parts) == 1 and "," in cleaned:
            parts = [p.strip() for p in cleaned.split(",") if p.strip()]
        return (parts, "OR") if len(parts) > 1 else ([cleaned], "SINGLE")

    # AUTO mode
    if _AND_SPLIT_RE.search(cleaned):
        parts = [p.strip() for p in _AND_SPLIT_RE.split(cleaned) if p.strip()]
        if len(parts) > 1:
            return parts, "AND"
    if _OR_SPLIT_RE.search(cleaned):
        parts = [p.strip() for p in _OR_SPLIT_RE.split(cleaned) if p.strip()]
        if len(parts) > 1:
            return parts, "OR"
    return [cleaned], "SINGLE"


def fuse_clause_scores(
    clause_timelines: list[np.ndarray],
    boolean_mode: BooleanMode,
) -> np.ndarray:
    """Combine per-clause similarity timelines using SINGLE, AND (min), or OR (max)."""
    if not clause_timelines:
        return np.zeros(0, dtype=np.float32)
    if len(clause_timelines) == 1 or boolean_mode == "SINGLE":
        return np.asarray(clause_timelines[0], dtype=np.float32)
    stacked = np.stack([np.asarray(t, dtype=np.float32) for t in clause_timelines], axis=0)
    if boolean_mode == "AND":
        return np.min(stacked, axis=0)
    return np.max(stacked, axis=0)


def smooth_scores_moving_average(
    scores: np.ndarray,
    *,
    window_sec: float = 3.0,
    fps: float = 1.0,
) -> np.ndarray:
    """Apply a centered moving-average temporal smoother (default 3 seconds)."""
    arr = np.asarray(scores, dtype=np.float32)
    n = arr.shape[0]
    if n <= 1:
        return arr.copy()
    k = max(1, int(round(window_sec * fps)))
    if k <= 1:
        return arr.copy()
    kernel = np.ones(k, dtype=np.float32)
    sums = np.convolve(arr, kernel, mode="same")
    counts = np.convolve(np.ones(n, dtype=np.float32), kernel, mode="same")
    return sums / np.maximum(counts, 1.0)


def select_nms_windows(
    scores: np.ndarray,
    *,
    duration_sec: float,
    fps: float = 1.0,
    top_k: int = 3,
    expand_sec: float = 15.0,
    min_separation_sec: float = 10.0,
) -> list[CoarseWindow]:
    """Select up to `top_k` non-overlapping temporal peaks via NMS, expanded by ±`expand_sec`."""
    arr = np.asarray(scores, dtype=np.float32).copy()
    n = arr.shape[0]
    if n == 0 or duration_sec <= 0:
        return []

    suppressed = np.zeros(n, dtype=bool)
    sep_frames = max(1, int(round(min_separation_sec * fps)))
    windows: list[CoarseWindow] = []

    for idx_num in range(top_k):
        masked = np.where(suppressed, -np.inf, arr)
        peak_idx = int(np.argmax(masked))
        peak_val = float(masked[peak_idx])
        if not np.isfinite(peak_val):
            break

        peak_t = peak_idx / max(fps, 1e-6)
        start_sec = round(max(0.0, peak_t - expand_sec), 2)
        end_sec = round(min(duration_sec, peak_t + expand_sec), 2)
        if end_sec <= start_sec:
            end_sec = round(min(duration_sec, start_sec + 1.0), 2)

        windows.append(
            CoarseWindow(
                window_id=f"win_{idx_num + 1}",
                start_sec=start_sec,
                end_sec=end_sec,
                peak_score=round(peak_val, 4),
            )
        )

        # Suppress neighborhood around peak (and full window if it already covers entire video)
        lo = max(0, peak_idx - sep_frames)
        hi = min(n, peak_idx + sep_frames + 1)
        suppressed[lo:hi] = True
        if start_sec <= 0.0 and end_sec >= duration_sec:
            break

    return windows


def merge_overlapping_moments(
    moments: list[MatchedMoment],
    *,
    gap_sec: float = 1.0,
) -> list[MatchedMoment]:
    """Merge overlapping or near-adjacent verified moments into clean sorted intervals."""
    valid = [m for m in moments if m.end_sec > m.start_sec]
    if not valid:
        return []

    ordered = sorted(valid, key=lambda m: (m.start_sec, m.end_sec))
    merged: list[MatchedMoment] = [ordered[0]]

    for current in ordered[1:]:
        prev = merged[-1]
        if current.start_sec <= prev.end_sec + gap_sec:
            merged[-1] = MatchedMoment(
                start_sec=round(min(prev.start_sec, current.start_sec), 2),
                end_sec=round(max(prev.end_sec, current.end_sec), 2),
                confidence=round(max(prev.confidence, current.confidence), 3),
                action_verified=prev.action_verified or current.action_verified,
                description=prev.description
                if len(prev.description) >= len(current.description)
                else current.description,
            )
        else:
            merged.append(current)

    return merged


def _apply_transcript_boost(
    scores: np.ndarray,
    video: IndexedVideo,
    sub_queries: list[str],
    boost: float = 0.2,
) -> np.ndarray:
    """Boost per-second timeline where Whisper transcript segments match query keywords."""
    if not video.transcript_segments or scores.size == 0:
        return scores
    tokens = {
        tok.lower()
        for q in sub_queries
        for tok in re.findall(r"[a-zA-Z0-9]{3,}", q)
    }
    if not tokens:
        return scores

    boosted = scores.copy()
    fps = max(video.fps_indexed, 1e-6)
    for seg in video.transcript_segments:
        seg_lower = seg.text.lower()
        if any(tok in seg_lower for tok in tokens):
            i_start = max(0, int(seg.start_sec * fps))
            i_end = min(scores.size, int(np.ceil(seg.end_sec * fps)) + 1)
            boosted[i_start:i_end] += boost
    return boosted


async def _extract_dense_window_frames(
    *,
    video_file_path: str,
    query_id: str,
    window: CoarseWindow,
    dense_fps: float,
    storage: StorageBackend,
    max_width: int = 512,
    timeout_sec: float = 60.0,
) -> tuple[list[str], list[float]]:
    """Extract dense frames inside `[window.start_sec, window.end_sec]` and save to storage."""
    ffmpeg_bin = resolve_binary("ffmpeg")
    if not ffmpeg_bin:
        raise RuntimeError("ffmpeg binary is not available on PATH")

    duration = max(window.end_sec - window.start_sec, 0.5)
    keys: list[str] = []
    timestamps: list[float] = []

    with tempfile.TemporaryDirectory(prefix="clipvault_dense_") as tmpdir:
        tmp_path = Path(tmpdir)
        out_pattern = str(tmp_path / "dense_%05d.jpg")
        vf = f"fps={dense_fps},scale='min({max_width},iw)':-2"
        proc = await asyncio.create_subprocess_exec(
            ffmpeg_bin,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-ss",
            f"{window.start_sec:.3f}",
            "-t",
            f"{duration:.3f}",
            "-i",
            video_file_path,
            "-vf",
            vf,
            "-q:v",
            "5",
            out_pattern,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        _, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout_sec)
        if proc.returncode != 0:
            raise RuntimeError(
                f"Dense frame extraction failed: {stderr.decode('utf-8', errors='ignore')}"
            )

        files = sorted(tmp_path.glob("dense_*.jpg"))
        for idx, frame_file in enumerate(files):
            ts = round(window.start_sec + (idx / max(dense_fps, 1e-6)), 2)
            key = f"moments/{query_id}/{window.window_id}/t_{ts:.2f}s.jpg"
            saved_key = await storage.put_bytes(
                key,
                await asyncio.to_thread(frame_file.read_bytes),
                content_type="image/jpeg",
            )
            keys.append(saved_key)
            timestamps.append(ts)

    return keys, timestamps


async def run_moment_search(
    *,
    video_id: str,
    payload: MomentSearchRequest,
    db: DatabaseManager,
    storage: StorageBackend,
    settings: Settings,
) -> MomentQuery:
    """Execute Stage 2 coarse retrieval, dense window extraction, and Stage 3 grounding/queue."""
    video_doc = await db.indexed_videos.find_one({"_id": video_id})
    if video_doc is None:
        raise KeyError(f"IndexedVideo {video_id} not found")
    video = IndexedVideo.model_validate(video_doc)
    if video.index_status != "READY" or not video.faiss_index_path:
        raise ValueError(f"Video {video_id} is not ready for search (status={video.index_status})")

    sub_queries, boolean_mode = parse_boolean_query(payload.query_text, payload.boolean_mode)
    query_doc = MomentQuery(
        video_id=video_id,
        query_text=payload.query_text.strip(),
        sub_queries=sub_queries,
        boolean_mode=boolean_mode,
        pipeline_status="RETRIEVING",
    )
    await db.moment_queries.insert_one(query_doc.model_dump(by_alias=True))

    try:
        # Stage 2: Coarse Window Retrieval
        if payload.force_full_scan and video.duration_sec <= settings.short_video_fastpath_sec:
            coarse_windows = [
                CoarseWindow(
                    window_id="win_1",
                    start_sec=0.0,
                    end_sec=round(video.duration_sec, 2),
                    peak_score=1.0,
                )
            ]
        else:
            def _compute_timeline() -> np.ndarray:
                index = faiss.read_index(video.faiss_index_path)  # type: ignore[arg-type]
                n_frames = int(index.ntotal)
                if n_frames == 0:
                    return np.zeros(0, dtype=np.float32)

                frame_vecs = np.vstack(
                    [index.reconstruct(i) for i in range(n_frames)]
                ).astype(np.float32)

                embedder = get_embedder(settings)
                clause_timelines: list[np.ndarray] = []
                for clause in sub_queries:
                    q_vec = embedder.embed_text(clause)
                    sims = frame_vecs @ q_vec
                    clause_timelines.append(sims.astype(np.float32))

                fused = fuse_clause_scores(clause_timelines, boolean_mode)
                fused = _apply_transcript_boost(fused, video, sub_queries)
                return smooth_scores_moving_average(
                    fused, window_sec=3.0, fps=video.fps_indexed
                )

            timeline = await asyncio.to_thread(_compute_timeline)
            coarse_windows = select_nms_windows(
                timeline,
                duration_sec=video.duration_sec,
                fps=video.fps_indexed,
                top_k=payload.top_k_windows,
                expand_sec=15.0,
            )

        # Extract dense 2 FPS frames inside each shortlisted coarse window
        enriched_windows: list[CoarseWindow] = []
        for win in coarse_windows:
            keys, timestamps = await _extract_dense_window_frames(
                video_file_path=video.file_path,
                query_id=query_doc.id,
                window=win,
                dense_fps=settings.moment_dense_fps,
                storage=storage,
            )
            enriched_windows.append(
                win.model_copy(
                    update={
                        "dense_frame_keys": keys,
                        "dense_frame_timestamps": timestamps,
                    }
                )
            )

        await db.moment_queries.update_one(
            {"_id": query_doc.id},
            {
                "$set": {
                    "coarse_windows": [w.model_dump() for w in enriched_windows],
                    "pipeline_status": "READY_FOR_GROUNDING",
                    "updated_at": utc_now(),
                }
            },
        )

        # Stage 3: Inline VLM grounding unless VLM_PROVIDER == "colab_worker"
        if settings.vlm_provider != "colab_worker":
            from app.services.vlm_engine import ground_temporal_window

            all_moments: list[MatchedMoment] = []
            for win in enriched_windows:
                frame_bytes: list[bytes] = []
                for key in win.dense_frame_keys:
                    try:
                        frame_bytes.append(await storage.get_bytes(key))
                    except FileNotFoundError:
                        logger.warning("Missing dense frame key %s", key)

                result = await ground_temporal_window(
                    query_text=query_doc.query_text,
                    window=win,
                    frame_bytes_list=frame_bytes,
                    settings=settings,
                )
                all_moments.extend(result.moments)

            merged = merge_overlapping_moments(all_moments)
            await db.moment_queries.update_one(
                {"_id": query_doc.id},
                {
                    "$set": {
                        "matched_moments": [m.model_dump() for m in merged],
                        "pipeline_status": "COMPLETED",
                        "updated_at": utc_now(),
                    }
                },
            )

        final_doc = await db.moment_queries.find_one({"_id": query_doc.id})
        return MomentQuery.model_validate(final_doc)
    except Exception as exc:
        logger.exception("Moment retrieval failed for query_id=%s", query_doc.id)
        await db.moment_queries.update_one(
            {"_id": query_doc.id},
            {
                "$set": {
                    "pipeline_status": "FAILED",
                    "error_message": str(exc),
                    "updated_at": utc_now(),
                }
            },
        )
        failed_doc = await db.moment_queries.find_one({"_id": query_doc.id})
        return MomentQuery.model_validate(failed_doc)
