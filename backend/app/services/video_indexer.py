"""Async video metadata probing, 1-FPS frame extraction, FAISS indexing, and optional Whisper."""

import asyncio
import hashlib
import json
import logging
import tempfile
from pathlib import Path
from typing import Any, Protocol

import faiss
import numpy as np
from PIL import Image

from app.core.config import Settings
from app.core.db import DatabaseManager
from app.models.job import utc_now
from app.models.moment import IndexedVideo, TranscriptSegment
from app.services.frame_extractor import resolve_binary

logger = logging.getLogger(__name__)

MOCK_EMBED_DIM = 16


class FrameEmbedder(Protocol):
    """Protocol for pluggable image/text vector embedders used in Stage 1 & Stage 2."""

    def embed_images(self, image_paths: list[Path]) -> np.ndarray:
        """Return L2-normalized float32 matrix of shape (N, D)."""

    def embed_text(self, text: str) -> np.ndarray:
        """Return L2-normalized float32 vector of shape (D,)."""


def _l2_normalize(mat: np.ndarray) -> np.ndarray:
    arr = np.asarray(mat, dtype=np.float32)
    if arr.ndim == 1:
        norm = float(np.linalg.norm(arr))
        return arr / norm if norm > 1e-8 else arr
    norms = np.linalg.norm(arr, axis=1, keepdims=True)
    norms = np.where(norms > 1e-8, norms, 1.0)
    return arr / norms


class MockTestEmbedder:
    """Deterministic RGB/histogram embedder for fast, reproducible CI & E2E testing."""

    def embed_images(self, image_paths: list[Path]) -> np.ndarray:
        vectors: list[np.ndarray] = []
        for path in image_paths:
            with Image.open(path) as img:
                rgb = img.convert("RGB").resize((64, 64), Image.Resampling.BILINEAR)
                arr = np.asarray(rgb, dtype=np.float32) / 255.0

            r_mean = float(arr[:, :, 0].mean())
            g_mean = float(arr[:, :, 1].mean())
            b_mean = float(arr[:, :, 2].mean())

            r_dom = max(r_mean - 0.5 * (g_mean + b_mean), 0.0)
            g_dom = max(g_mean - 0.5 * (r_mean + b_mean), 0.0)
            b_dom = max(b_mean - 0.5 * (r_mean + g_mean), 0.0)

            luma = 0.299 * r_mean + 0.587 * g_mean + 0.114 * b_mean
            contrast = float(arr.std())

            # 8-bin coarse luminance histogram
            gray = 0.299 * arr[:, :, 0] + 0.587 * arr[:, :, 1] + 0.114 * arr[:, :, 2]
            hist, _ = np.histogram(gray, bins=8, range=(0.0, 1.0))
            hist_norm = hist.astype(np.float32) / max(float(hist.sum()), 1.0)

            vec = np.zeros(MOCK_EMBED_DIM, dtype=np.float32)
            vec[0] = r_dom * 3.0
            vec[1] = g_dom * 3.0
            vec[2] = b_dom * 3.0
            vec[3] = r_mean
            vec[4] = g_mean
            vec[5] = b_mean
            vec[6] = luma
            vec[7] = max(1.0 - luma, 0.0) * 0.5 + contrast * 0.2
            vec[8:16] = hist_norm * 0.25
            vectors.append(vec)

        if not vectors:
            return np.zeros((0, MOCK_EMBED_DIM), dtype=np.float32)
        return _l2_normalize(np.stack(vectors, axis=0))

    def embed_text(self, text: str) -> np.ndarray:
        lower = text.lower()
        vec = np.zeros(MOCK_EMBED_DIM, dtype=np.float32)
        matched = False

        if any(w in lower for w in ("red", "crimson", "scarlet", "fire", "eating", "middle")):
            vec[0] += 3.0
            vec[3] += 1.0
            matched = True
        if any(w in lower for w in ("green", "forest", "grass", "nature", "emerald", "end")):
            vec[1] += 3.0
            vec[4] += 1.0
            matched = True
        if any(w in lower for w in ("blue", "ocean", "sky", "water", "running", "start")):
            vec[2] += 3.0
            vec[5] += 1.0
            matched = True
        if any(w in lower for w in ("bright", "white", "light")):
            vec[6] += 2.0
            matched = True
        if any(w in lower for w in ("dark", "black", "night")):
            vec[7] += 2.0
            matched = True

        if not matched:
            digest = hashlib.sha256(lower.encode("utf-8")).digest()
            raw = np.frombuffer(digest[:MOCK_EMBED_DIM], dtype=np.uint8).astype(np.float32)
            vec = (raw / 255.0) + 0.05

        return _l2_normalize(vec)


class SigLIP2Embedder:
    """Lazy-loaded SigLIP2 image/text embedder (google/siglip2-so400m-patch14-384)."""

    def __init__(self, model_name: str) -> None:
        self._model_name = model_name
        self._model: Any = None
        self._processor: Any = None
        self._device: str = "cpu"

    def _ensure_loaded(self) -> None:
        if self._model is not None:
            return
        try:
            import torch
            from transformers import AutoModel, AutoProcessor
        except ImportError as exc:
            raise RuntimeError(
                "SigLIP2 requires optional ML dependencies (`pip install -e '.[ml]'`) "
                "or set EMBEDDING_PROVIDER=mock_test."
            ) from exc

        self._device = "cuda" if torch.cuda.is_available() else "cpu"
        self._processor = AutoProcessor.from_pretrained(self._model_name)
        self._model = AutoModel.from_pretrained(self._model_name).to(self._device)
        self._model.eval()

    def embed_images(self, image_paths: list[Path]) -> np.ndarray:
        self._ensure_loaded()
        import torch

        if not image_paths:
            return np.zeros((0, 1), dtype=np.float32)

        batch_size = 16
        chunks: list[np.ndarray] = []
        for i in range(0, len(image_paths), batch_size):
            batch_paths = image_paths[i : i + batch_size]
            pil_images = [Image.open(p).convert("RGB") for p in batch_paths]
            try:
                inputs = self._processor(images=pil_images, return_tensors="pt").to(self._device)
                with torch.no_grad():
                    feats = self._model.get_image_features(**inputs)
                chunks.append(feats.detach().cpu().numpy().astype(np.float32))
            finally:
                for im in pil_images:
                    im.close()
        return _l2_normalize(np.concatenate(chunks, axis=0))

    def embed_text(self, text: str) -> np.ndarray:
        self._ensure_loaded()
        import torch

        inputs = self._processor(
            text=[text],
            padding="max_length",
            truncation=True,
            return_tensors="pt",
        ).to(self._device)
        with torch.no_grad():
            feats = self._model.get_text_features(**inputs)
        vec = feats.detach().cpu().numpy().astype(np.float32)[0]
        return _l2_normalize(vec)


_EMBEDDER_CACHE: dict[tuple[str, str], FrameEmbedder] = {}


def get_embedder(settings: Settings) -> FrameEmbedder:
    """Return cached FrameEmbedder instance based on `EMBEDDING_PROVIDER`."""
    key = (settings.embedding_provider, settings.siglip_model_name)
    if key not in _EMBEDDER_CACHE:
        if settings.embedding_provider == "mock_test":
            _EMBEDDER_CACHE[key] = MockTestEmbedder()
        else:
            _EMBEDDER_CACHE[key] = SigLIP2Embedder(settings.siglip_model_name)
    return _EMBEDDER_CACHE[key]


async def probe_video_metadata(
    file_path: str,
    timeout_sec: float = 20.0,
) -> tuple[float, int | None, int | None]:
    """Probe `(duration_sec, width, height)` asynchronously via `ffprobe`."""
    ffprobe_bin = resolve_binary("ffprobe")
    if not ffprobe_bin:
        raise RuntimeError("ffprobe binary is not available on PATH")

    proc = await asyncio.create_subprocess_exec(
        ffprobe_bin,
        "-v",
        "error",
        "-show_entries",
        "format=duration:stream=width,height,codec_type",
        "-of",
        "json",
        file_path,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout_sec)
    if proc.returncode != 0:
        raise RuntimeError(
            f"ffprobe failed for {file_path}: {stderr.decode('utf-8', errors='ignore')}"
        )

    payload = json.loads(stdout.decode("utf-8", errors="ignore") or "{}")
    duration_raw = (payload.get("format") or {}).get("duration")
    duration_sec = float(duration_raw) if duration_raw is not None else 0.0

    width: int | None = None
    height: int | None = None
    for stream in payload.get("streams") or []:
        if isinstance(stream, dict) and stream.get("codec_type") == "video":
            w = stream.get("width")
            h = stream.get("height")
            width = int(w) if isinstance(w, int) else None
            height = int(h) if isinstance(h, int) else None
            break

    return duration_sec, width, height


async def _extract_index_frames(
    file_path: str,
    out_dir: Path,
    fps: float,
    max_width: int = 384,
    timeout_sec: float = 180.0,
) -> list[Path]:
    """Extract evenly sampled JPEG frames at `fps` (max `384px`) using async `ffmpeg`."""
    ffmpeg_bin = resolve_binary("ffmpeg")
    if not ffmpeg_bin:
        raise RuntimeError("ffmpeg binary is not available on PATH")

    pattern = str(out_dir / "frame_%06d.jpg")
    vf = f"fps={fps},scale='min({max_width},iw)':-2"
    proc = await asyncio.create_subprocess_exec(
        ffmpeg_bin,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        file_path,
        "-vf",
        vf,
        "-q:v",
        "5",
        pattern,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    _, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout_sec)
    if proc.returncode != 0:
        raise RuntimeError(
            f"ffmpeg frame extraction failed: {stderr.decode('utf-8', errors='ignore')}"
        )
    return sorted(out_dir.glob("frame_*.jpg"))


def _run_whisper_transcription(file_path: str) -> list[TranscriptSegment]:
    """Optionally transcribe audio via local `faster-whisper`."""
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        logger.warning("faster-whisper is not installed; skipping audio transcript indexing.")
        return []

    model = WhisperModel("base", device="auto", compute_type="int8")
    segments_iter, _ = model.transcribe(file_path, beam_size=1)
    segments: list[TranscriptSegment] = []
    for seg in segments_iter:
        text = str(seg.text).strip()
        if text:
            segments.append(
                TranscriptSegment(
                    start_sec=max(0.0, float(seg.start)),
                    end_sec=max(float(seg.start), float(seg.end)),
                    text=text,
                )
            )
    return segments


async def index_video_file(
    video_id: str,
    db: DatabaseManager,
    settings: Settings,
) -> IndexedVideo:
    """Index a local video into a FAISS `IndexFlatIP` file and mark `READY` in MongoDB."""
    doc = await db.indexed_videos.find_one({"_id": video_id})
    if doc is None:
        raise KeyError(f"IndexedVideo {video_id} not found")
    video = IndexedVideo.model_validate(doc)

    await db.indexed_videos.update_one(
        {"_id": video_id},
        {"$set": {"index_status": "INDEXING", "error_message": None, "updated_at": utc_now()}},
    )

    try:
        file_path = Path(video.file_path)
        if not file_path.is_file():
            raise FileNotFoundError(f"Video file not found on disk: {video.file_path}")

        duration_sec, width, height = await probe_video_metadata(str(file_path))
        fps = settings.moment_index_fps

        with tempfile.TemporaryDirectory(prefix="clipvault_index_") as tmpdir:
            frame_paths = await _extract_index_frames(
                str(file_path),
                Path(tmpdir),
                fps=fps,
                max_width=384,
            )
            if not frame_paths:
                raise RuntimeError("No frames could be extracted from video for indexing")

            embedder = get_embedder(settings)
            vectors = await asyncio.to_thread(embedder.embed_images, frame_paths)

        index_dir = settings.resolved_faiss_index_dir()
        index_dir.mkdir(parents=True, exist_ok=True)
        index_path = index_dir / f"{video_id}.faiss"

        def _write_faiss() -> None:
            dim = int(vectors.shape[1])
            index = faiss.IndexFlatIP(dim)
            index.add(np.ascontiguousarray(vectors, dtype=np.float32))
            faiss.write_index(index, str(index_path))

        await asyncio.to_thread(_write_faiss)

        transcript_segments: list[TranscriptSegment] = []
        if settings.enable_whisper_transcript:
            transcript_segments = await asyncio.to_thread(
                _run_whisper_transcription, str(file_path)
            )

        await db.indexed_videos.update_one(
            {"_id": video_id},
            {
                "$set": {
                    "duration_sec": duration_sec,
                    "width": width,
                    "height": height,
                    "fps_indexed": fps,
                    "frame_count": int(vectors.shape[0]),
                    "faiss_index_path": str(index_path),
                    "transcript_segments": [s.model_dump() for s in transcript_segments],
                    "index_status": "READY",
                    "error_message": None,
                    "updated_at": utc_now(),
                }
            },
        )
    except Exception as exc:
        logger.exception("Video indexing failed for video_id=%s", video_id)
        await db.indexed_videos.update_one(
            {"_id": video_id},
            {
                "$set": {
                    "index_status": "FAILED",
                    "error_message": str(exc),
                    "updated_at": utc_now(),
                }
            },
        )

    updated = await db.indexed_videos.find_one({"_id": video_id})
    return IndexedVideo.model_validate(updated)
