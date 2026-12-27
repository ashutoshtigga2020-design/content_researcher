"""Residential async keyframe extractor using ffmpeg/ffprobe and optional local yt-dlp."""

import asyncio
import io
import logging
import os
import shutil
import tempfile
from pathlib import Path

import httpx
from PIL import Image, ImageDraw

from app.core.config import Settings
from app.core.storage import StorageBackend
from app.models.candidate import VideoCandidate

logger = logging.getLogger(__name__)

DEFAULT_FRAME_RATIOS: tuple[float, ...] = (0.15, 0.40, 0.65, 0.85)


def resolve_binary(name: str) -> str | None:
    """Locate an executable on PATH or common Windows WinGet package locations."""
    found = shutil.which(name)
    if found:
        return found

    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        winget_link = Path(local_app_data) / "Microsoft" / "WinGet" / "Links" / f"{name}.exe"
        if winget_link.is_file():
            return str(winget_link)
        packages_dir = Path(local_app_data) / "Microsoft" / "WinGet" / "Packages"
        if packages_dir.is_dir():
            for match in packages_dir.glob(f"Gyan.FFmpeg*/**/bin/{name}.exe"):
                if match.is_file():
                    return str(match)
    return None


def compute_seek_timestamps(duration_sec: float, count: int = 4) -> list[float]:
    """Compute evenly spaced seek timestamps (default 15%, 40%, 65%, 85%)."""
    safe_duration = max(duration_sec, 1.0)
    ratios = (
        DEFAULT_FRAME_RATIOS
        if count == 4
        else tuple((i + 0.5) / count for i in range(count))
    )
    upper = max(safe_duration - 0.1, 0.1)
    return [round(min(max(safe_duration * r, 0.1), upper), 3) for r in ratios]


async def probe_duration(source: str, timeout_sec: float = 15.0) -> float | None:
    """Probe media duration in seconds using `ffprobe` asynchronously."""
    ffprobe_bin = resolve_binary("ffprobe")
    if not ffprobe_bin:
        return None
    try:
        proc = await asyncio.create_subprocess_exec(
            ffprobe_bin,
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            source,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout_sec)
        if proc.returncode == 0 and stdout:
            val = float(stdout.decode("utf-8", errors="ignore").strip())
            if val > 0:
                return val
    except Exception as exc:
        logger.warning("ffprobe failed for source=%s: %s", source, exc)
    return None


def _resize_jpeg_bytes(raw_bytes: bytes, max_width: int = 768, quality: int = 80) -> bytes:
    """Decode image bytes with Pillow, resize to <= max_width, and re-encode as JPEG."""
    with Image.open(io.BytesIO(raw_bytes)) as img:
        rgb = img.convert("RGB")
        if rgb.width > max_width:
            ratio = max_width / float(rgb.width)
            new_height = max(1, int(round(rgb.height * ratio)))
            rgb = rgb.resize((max_width, new_height), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        rgb.save(buf, format="JPEG", quality=quality, optimize=True)
        return buf.getvalue()


async def extract_keyframes_ffmpeg(
    source: str,
    storage: StorageBackend,
    candidate_id: str,
    *,
    count: int = 4,
    max_width: int = 768,
    duration_hint: float | None = None,
    timeout_sec: float = 30.0,
) -> list[str]:
    """Extract `count` evenly spaced keyframes via fast input seeking and upload to storage."""
    ffmpeg_bin = resolve_binary("ffmpeg")
    if not ffmpeg_bin:
        raise RuntimeError("ffmpeg binary is not available on PATH")

    probed = await probe_duration(source)
    duration = probed or duration_hint or 10.0
    timestamps = compute_seek_timestamps(duration, count=count)

    keys: list[str] = []
    with tempfile.TemporaryDirectory(prefix="clipvault_frames_") as tmpdir:
        tmp_path = Path(tmpdir)
        for idx, ts in enumerate(timestamps, start=1):
            out_file = tmp_path / f"frame_{idx}.jpg"
            scale_filter = f"scale='min({max_width},iw)':-2"
            proc = await asyncio.create_subprocess_exec(
                ffmpeg_bin,
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-ss",
                f"{ts:.3f}",
                "-i",
                source,
                "-frames:v",
                "1",
                "-vf",
                scale_filter,
                "-q:v",
                "4",
                str(out_file),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            try:
                _, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout_sec)
            except TimeoutError:
                proc.kill()
                await proc.wait()
                logger.warning("ffmpeg timed out at t=%.2fs for %s", ts, candidate_id)
                continue

            if proc.returncode != 0 or not out_file.is_file() or out_file.stat().st_size == 0:
                logger.warning(
                    "ffmpeg frame extraction failed at t=%.2fs for %s: %s",
                    ts,
                    candidate_id,
                    stderr.decode("utf-8", errors="ignore").strip(),
                )
                continue

            jpeg_bytes = _resize_jpeg_bytes(out_file.read_bytes(), max_width=max_width)
            key = f"{candidate_id}/frame_{idx}.jpg"
            saved_key = await storage.put_bytes(key, jpeg_bytes, content_type="image/jpeg")
            keys.append(saved_key)

    return keys


async def _resolve_ytdlp_stream_url(video_url: str, max_retries: int = 2) -> str | None:
    """Resolve a direct stream URL via local `yt-dlp` with timeout and exponential backoff."""
    ytdlp_bin = resolve_binary("yt-dlp")
    if not ytdlp_bin:
        return None
    for attempt in range(max_retries):
        try:
            proc = await asyncio.create_subprocess_exec(
                ytdlp_bin,
                "--no-warnings",
                "--get-url",
                "-f",
                "best[height<=720][ext=mp4]/best[ext=mp4]/best",
                video_url,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=20.0)
            if proc.returncode == 0 and stdout:
                url = stdout.decode("utf-8", errors="ignore").strip().splitlines()[0].strip()
                if url.startswith("http"):
                    return url
        except Exception as exc:
            logger.warning("yt-dlp attempt %d failed for %s: %s", attempt + 1, video_url, exc)
        await asyncio.sleep(0.5 * (2**attempt))
    return None


async def extract_youtube_keyframes(
    candidate: VideoCandidate,
    storage: StorageBackend,
    settings: Settings,
    *,
    client: httpx.AsyncClient | None = None,
) -> list[str]:
    """Extract keyframes for YouTube CC using thumbnails first and optional local yt-dlp."""
    if settings.enable_ytdlp_frames:
        resolved_url = await _resolve_ytdlp_stream_url(candidate.source_url)
        if resolved_url:
            try:
                keys = await extract_keyframes_ffmpeg(
                    resolved_url,
                    storage,
                    candidate.id,
                    count=settings.keyframe_count,
                    max_width=settings.keyframe_max_width,
                    duration_hint=candidate.duration_sec,
                )
                if keys:
                    return keys
            except Exception as exc:
                logger.warning(
                    "yt-dlp ffmpeg extraction failed for %s; falling back to thumbnails: %s",
                    candidate.source_id,
                    exc,
                )

    thumb_urls = [
        f"https://i.ytimg.com/vi/{candidate.source_id}/maxresdefault.jpg",
        f"https://i.ytimg.com/vi/{candidate.source_id}/hq1.jpg",
        f"https://i.ytimg.com/vi/{candidate.source_id}/hq2.jpg",
        f"https://i.ytimg.com/vi/{candidate.source_id}/hq3.jpg",
    ]
    close_client = client is None
    http = client or httpx.AsyncClient(timeout=15.0)
    keys: list[str] = []
    try:
        for idx, url in enumerate(thumb_urls[: settings.keyframe_count], start=1):
            try:
                resp = await http.get(url)
                if resp.status_code != 200 or not resp.content:
                    continue
                jpeg_bytes = _resize_jpeg_bytes(
                    resp.content, max_width=settings.keyframe_max_width
                )
                key = f"{candidate.id}/frame_{idx}.jpg"
                saved = await storage.put_bytes(key, jpeg_bytes, content_type="image/jpeg")
                keys.append(saved)
            except Exception as exc:
                logger.warning("YouTube thumbnail fetch failed (%s): %s", url, exc)
    finally:
        if close_client:
            await http.aclose()
    return keys


async def generate_synthetic_keyframes(
    storage: StorageBackend,
    candidate_id: str,
    title: str,
    *,
    count: int = 4,
    max_width: int = 768,
) -> list[str]:
    """Generate valid deterministic JPEG filmstrip frames for test-connector candidates."""
    width = min(max_width, 768)
    height = int(width * 9 / 16)
    palettes = [
        (30, 58, 95),
        (45, 78, 72),
        (78, 54, 42),
        (58, 44, 82),
    ]
    keys: list[str] = []
    for idx in range(1, count + 1):
        bg = palettes[(idx - 1) % len(palettes)]
        img = Image.new("RGB", (width, height), color=bg)
        draw = ImageDraw.Draw(img)
        draw.rectangle([24, 24, width - 24, height - 24], outline=(230, 230, 230), width=3)
        label = f"ClipVault Frame {idx}/{count} | {title[:42]}"
        draw.text((40, height // 2 - 10), label, fill=(245, 245, 245))
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=80)
        key = f"{candidate_id}/frame_{idx}.jpg"
        saved = await storage.put_bytes(key, buf.getvalue(), content_type="image/jpeg")
        keys.append(saved)
    return keys


async def extract_candidate_keyframes(
    candidate: VideoCandidate,
    storage: StorageBackend,
    settings: Settings,
    *,
    client: httpx.AsyncClient | None = None,
) -> list[str]:
    """Extract keyframes for any candidate according to platform and test mode."""
    if settings.enable_test_connector and not candidate.stream_url:
        return await generate_synthetic_keyframes(
            storage,
            candidate.id,
            candidate.title,
            count=settings.keyframe_count,
            max_width=settings.keyframe_max_width,
        )

    if candidate.platform == "youtube_cc":
        keys = await extract_youtube_keyframes(candidate, storage, settings, client=client)
        if keys:
            return keys

    if candidate.stream_url:
        try:
            keys = await extract_keyframes_ffmpeg(
                candidate.stream_url,
                storage,
                candidate.id,
                count=settings.keyframe_count,
                max_width=settings.keyframe_max_width,
                duration_hint=candidate.duration_sec,
            )
            if keys:
                return keys
        except Exception as exc:
            logger.warning("Direct ffmpeg extraction failed for %s: %s", candidate.id, exc)

    # Final fallback: try candidate thumbnail_url if available
    if candidate.thumbnail_url:
        close_client = client is None
        http = client or httpx.AsyncClient(timeout=15.0)
        try:
            resp = await http.get(candidate.thumbnail_url)
            if resp.status_code == 200 and resp.content:
                jpeg_bytes = _resize_jpeg_bytes(
                    resp.content, max_width=settings.keyframe_max_width
                )
                key = f"{candidate.id}/frame_1.jpg"
                saved = await storage.put_bytes(key, jpeg_bytes, content_type="image/jpeg")
                return [saved]
        except Exception as exc:
            logger.warning("Thumbnail fallback failed for %s: %s", candidate.id, exc)
        finally:
            if close_client:
                await http.aclose()

    return []
