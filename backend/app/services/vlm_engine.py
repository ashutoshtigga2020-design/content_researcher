"""Pluggable VLM triage engine (colab_worker, ollama_local, openai_compatible, mock_test)."""

import base64
import json
import logging
from typing import Any

import httpx

from app.core.config import Settings
from app.core.db import DatabaseManager
from app.core.storage import StorageBackend
from app.models.candidate import VideoCandidate, VLMVerdict
from app.models.export import TraceAnalysis
from app.models.moment import CoarseWindow, GroundingResult, MatchedMoment
from app.services.lease_queue import submit_verdict

logger = logging.getLogger(__name__)


def build_triage_prompt(candidate: VideoCandidate, topic: str) -> str:
    """Build the shared structured VLM triage prompt for commercial footage screening."""
    return (
        "You are a strict copyright-safety and archival footage verification analyst.\n"
        f"Search Topic: {topic}\n"
        f"Title: {candidate.title}\n"
        f"Platform: {candidate.platform}\n"
        f"Uploader: {candidate.uploader_name} (Trust Tier: {candidate.uploader_trust_tier})\n"
        f"License: {candidate.raw_license} ({candidate.normalized_license})\n"
        f"Description: {candidate.description[:400]}\n\n"
        "Inspect the provided keyframes carefully for:\n"
        "1. Relevance to the search topic (topic_match_score 1-10).\n"
        "2. Visual style: archival_real, modern_real, 3d_or_ai_render, or "
        "slideshow_or_talking_head.\n"
        "3. Any TV network logos, stock watermarks, news chyrons, or channel overlays.\n"
        "4. Signs of AI-generated hoaxes or CGI renders masquerading as real footage.\n"
        "5. Commercial safety decision: APPROVE, MANUAL_REVIEW, or REJECT.\n"
        "Return ONLY valid JSON matching the required schema."
    )


def build_reference_trace_prompt() -> str:
    """Build structured VLM prompt for reverse-tracing a Reel/Short screenshot."""
    return (
        "You are an archival footage researcher. Inspect this screenshot from a social media "
        "Reel/Short and identify the likely subject, scientific or alternate names, estimated "
        "historical era, and 3-4 concise search queries suitable for Wikimedia Commons and "
        "Internet Archive to locate the clean Public Domain master clip. "
        "Return ONLY valid JSON matching the required schema."
    )


def _strip_json_fences(raw_text: str) -> str:
    """Strip optional markdown code fences around JSON output."""
    text = raw_text.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    return text


def evaluate_mock_verdict(candidate: VideoCandidate) -> VLMVerdict:
    """Deterministic local mock VLM judge for fast automated testing."""
    haystack = f"{candidate.title} {candidate.description}".upper()
    if "[WATERMARK]" in haystack:
        return VLMVerdict(
            topic_match_score=7,
            visual_style="archival_real",
            detected_watermarks_or_logos=["Broadcast TV Bug"],
            suspected_ai_hoax=False,
            uploader_looks_legitimate=True,
            commercial_decision="REJECT",
            reason="Detected visible broadcast TV watermark in mock_test mode.",
        )
    if "[AI_HOAX]" in haystack:
        return VLMVerdict(
            topic_match_score=4,
            visual_style="3d_or_ai_render",
            detected_watermarks_or_logos=[],
            suspected_ai_hoax=True,
            uploader_looks_legitimate=False,
            commercial_decision="REJECT",
            reason="Detected suspected AI-generated hoax clip in mock_test mode.",
        )
    return VLMVerdict(
        topic_match_score=9,
        visual_style="archival_real",
        detected_watermarks_or_logos=[],
        suspected_ai_hoax=False,
        uploader_looks_legitimate=candidate.uploader_trust_tier != "UNKNOWN",
        commercial_decision="APPROVE",
        reason="Clean archival footage verified by deterministic mock_test judge.",
    )


async def _call_ollama_json(
    *,
    prompt: str,
    images_b64: list[str],
    schema: dict[str, Any],
    settings: Settings,
    client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Call Ollama `/api/chat` with structured JSON schema and 1 retry on malformed JSON."""
    url = f"{settings.ollama_base_url.rstrip('/')}/api/chat"
    close_client = client is None
    http = client or httpx.AsyncClient(timeout=120.0)
    last_error: Exception | None = None
    try:
        for attempt in range(2):
            user_prompt = (
                prompt
                if attempt == 0
                else (
                    f"{prompt}\n\nIMPORTANT: Your previous response was not valid JSON. "
                    "Respond ONLY with a single valid JSON object matching the schema."
                )
            )
            payload: dict[str, Any] = {
                "model": settings.vlm_model_name,
                "stream": False,
                "format": schema,
                "messages": [
                    {
                        "role": "user",
                        "content": user_prompt,
                        "images": images_b64,
                    }
                ],
            }
            resp = await http.post(url, json=payload)
            resp.raise_for_status()
            body = resp.json()
            content = str(body.get("message", {}).get("content", ""))
            try:
                parsed = json.loads(_strip_json_fences(content))
                if isinstance(parsed, dict):
                    return parsed
                raise ValueError("VLM response JSON was not an object")
            except Exception as exc:
                last_error = exc
                logger.warning("Ollama JSON parse failed (attempt %d): %s", attempt + 1, exc)
        raise ValueError(f"Ollama returned malformed JSON after retry: {last_error}")
    finally:
        if close_client:
            await http.aclose()


async def _call_openai_compat_json(
    *,
    prompt: str,
    images_b64: list[str],
    schema: dict[str, Any],
    schema_name: str,
    settings: Settings,
    client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Call OpenAI-compatible `/chat/completions` with multimodal images and JSON schema."""
    base = settings.openai_compat_base_url.rstrip("/")
    url = f"{base}/chat/completions"
    headers = {"Content-Type": "application/json"}
    if settings.openai_compat_api_key:
        headers["Authorization"] = f"Bearer {settings.openai_compat_api_key}"

    close_client = client is None
    http = client or httpx.AsyncClient(timeout=120.0)
    last_error: Exception | None = None
    try:
        for attempt in range(2):
            text_prompt = (
                prompt
                if attempt == 0
                else f"{prompt}\n\nReturn ONLY a strict JSON object matching the schema."
            )
            content_parts: list[dict[str, Any]] = [{"type": "text", "text": text_prompt}]
            for b64 in images_b64:
                content_parts.append(
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:image/jpeg;base64,{b64}"},
                    }
                )
            payload: dict[str, Any] = {
                "model": settings.openai_compat_model or settings.vlm_model_name,
                "messages": [{"role": "user", "content": content_parts}],
                "response_format": {
                    "type": "json_schema",
                    "json_schema": {
                        "name": schema_name,
                        "strict": True,
                        "schema": schema,
                    },
                },
            }
            resp = await http.post(url, json=payload, headers=headers)
            resp.raise_for_status()
            body = resp.json()
            choices = body.get("choices") or []
            raw_content = str(choices[0]["message"]["content"]) if choices else ""
            try:
                parsed = json.loads(_strip_json_fences(raw_content))
                if isinstance(parsed, dict):
                    return parsed
                raise ValueError("OpenAI-compatible JSON was not an object")
            except Exception as exc:
                last_error = exc
                logger.warning(
                    "OpenAI-compatible JSON parse failed (attempt %d): %s",
                    attempt + 1,
                    exc,
                )
        raise ValueError(f"OpenAI-compatible VLM returned malformed JSON: {last_error}")
    finally:
        if close_client:
            await http.aclose()


async def evaluate_candidate_vlm(
    candidate: VideoCandidate,
    topic: str,
    image_bytes_list: list[bytes],
    settings: Settings,
    *,
    client: httpx.AsyncClient | None = None,
) -> VLMVerdict:
    """Evaluate a candidate using the active VLM provider and validate with Pydantic v2."""
    if settings.vlm_provider == "mock_test":
        return evaluate_mock_verdict(candidate)

    if settings.vlm_provider == "colab_worker":
        raise RuntimeError("colab_worker provider runs asynchronously via pull worker")

    images_b64 = [base64.b64encode(b).decode("ascii") for b in image_bytes_list]
    prompt = build_triage_prompt(candidate, topic)
    schema = VLMVerdict.model_json_schema()

    if settings.vlm_provider == "ollama_local":
        raw = await _call_ollama_json(
            prompt=prompt,
            images_b64=images_b64,
            schema=schema,
            settings=settings,
            client=client,
        )
        return VLMVerdict.model_validate(raw)

    if settings.vlm_provider == "openai_compatible":
        raw = await _call_openai_compat_json(
            prompt=prompt,
            images_b64=images_b64,
            schema=schema,
            schema_name="vlm_verdict",
            settings=settings,
            client=client,
        )
        return VLMVerdict.model_validate(raw)

    raise ValueError(f"Unsupported VLM_PROVIDER: {settings.vlm_provider}")


async def run_inline_vlm_for_job(
    job_id: str,
    db: DatabaseManager,
    storage: StorageBackend,
    settings: Settings,
    *,
    client: httpx.AsyncClient | None = None,
) -> int:
    """Run inline VLM triage for all READY_FOR_VLM candidates belonging to `job_id`."""
    if settings.vlm_provider == "colab_worker":
        return 0

    job_doc = await db.search_jobs.find_one({"_id": job_id})
    topic = str(job_doc.get("topic", "")) if job_doc else ""

    cursor = db.video_candidates.find(
        {"job_ids": job_id, "pipeline_status": "READY_FOR_VLM"}
    )
    docs = await cursor.to_list(length=500)
    processed = 0

    for doc in docs:
        candidate = VideoCandidate.model_validate(doc)
        image_bytes: list[bytes] = []
        for key in candidate.keyframe_keys:
            try:
                image_bytes.append(await storage.get_bytes(key))
            except FileNotFoundError:
                logger.warning("Missing keyframe %s for candidate %s", key, candidate.id)

        verdict = await evaluate_candidate_vlm(
            candidate,
            topic,
            image_bytes,
            settings,
            client=client,
        )
        result = await submit_verdict(
            db=db,
            candidate_id=candidate.id,
            worker_id=f"inline:{settings.vlm_provider}",
            verdict=verdict,
            require_lease_owner=False,
        )
        if result.accepted:
            processed += 1

    return processed


async def analyze_reference_image(
    image_bytes: bytes,
    settings: Settings,
    *,
    filename: str = "screenshot.png",
    client: httpx.AsyncClient | None = None,
) -> TraceAnalysis:
    """Extract subject, scientific/alt names, era, and archive queries from a screenshot."""
    if settings.vlm_provider in ("mock_test", "colab_worker"):
        stem = filename.rsplit(".", 1)[0].replace("_", " ").replace("-", " ").strip()
        subject = stem if stem and stem.lower() not in ("screenshot", "image", "sample") else (
            "Tasmanian tiger"
        )
        return TraceAnalysis(
            identified_subject=subject,
            scientific_or_alt_names=["Thylacinus cynocephalus", "Thylacine"],
            estimated_era="1930s archival film",
            search_queries=[
                subject,
                "Thylacinus cynocephalus",
                f"{subject} archival footage",
            ],
        )

    b64 = base64.b64encode(image_bytes).decode("ascii")
    prompt = build_reference_trace_prompt()
    schema = TraceAnalysis.model_json_schema()

    if settings.vlm_provider == "ollama_local":
        raw = await _call_ollama_json(
            prompt=prompt,
            images_b64=[b64],
            schema=schema,
            settings=settings,
            client=client,
        )
        return TraceAnalysis.model_validate(raw)

    if settings.vlm_provider == "openai_compatible":
        raw = await _call_openai_compat_json(
            prompt=prompt,
            images_b64=[b64],
            schema=schema,
            schema_name="trace_analysis",
            settings=settings,
            client=client,
        )
        return TraceAnalysis.model_validate(raw)

    raise ValueError(f"Unsupported VLM_PROVIDER: {settings.vlm_provider}")


def build_temporal_grounding_prompt(query_text: str, window: CoarseWindow) -> str:
    """Build structured VLM prompt for Stage 3 temporal grounding over dense frames."""
    ts_list = ", ".join(f"<{t:.1f}s>" for t in window.dense_frame_timestamps)
    return (
        "You are a precise temporal video grounding analyst.\n"
        f"Query: {query_text}\n"
        f"Window Range: [{window.start_sec:.2f}s, {window.end_sec:.2f}s]\n"
        f"Chronological Frame Timestamps: {ts_list}\n\n"
        "Inspect the frames in chronological order and identify exact [start_sec, end_sec] "
        "intervals where the queried action or condition actually occurs. "
        "Return ONLY valid JSON matching the GroundingResult schema."
    )


def _mock_ground_window(
    query_text: str,
    window: CoarseWindow,
    frame_bytes_list: list[bytes],
) -> GroundingResult:
    """Deterministic mock Stage 3 grounding using MockTestEmbedder over dense frames."""
    import tempfile
    from pathlib import Path

    from app.services.video_indexer import MockTestEmbedder

    timestamps = window.dense_frame_timestamps
    if not frame_bytes_list or not timestamps:
        return GroundingResult(
            query=query_text,
            window_start_sec=window.start_sec,
            window_end_sec=window.end_sec,
            moments=[
                MatchedMoment(
                    start_sec=window.start_sec,
                    end_sec=window.end_sec,
                    confidence=0.85,
                    action_verified=True,
                    description=f"Verified match for '{query_text}' in mock_test mode.",
                )
            ],
        )

    embedder = MockTestEmbedder()
    with tempfile.TemporaryDirectory(prefix="clipvault_mock_ground_") as tmpdir:
        paths: list[Path] = []
        for idx, raw in enumerate(frame_bytes_list):
            p = Path(tmpdir) / f"f_{idx:04d}.jpg"
            p.write_bytes(raw)
            paths.append(p)
        vecs = embedder.embed_images(paths)
    q_vec = embedder.embed_text(query_text)
    sims = (vecs @ q_vec).tolist()

    max_sim = max(sims)
    min_sim = min(sims)
    threshold = min_sim + 0.6 * (max_sim - min_sim) if (max_sim - min_sim) > 0.05 else max_sim - 0.1

    matched_indices = [i for i, s in enumerate(sims) if s >= threshold]
    if not matched_indices:
        matched_indices = [int(sims.index(max_sim))]

    step = (
        timestamps[1] - timestamps[0]
        if len(timestamps) >= 2
        else max(0.5, window.end_sec - window.start_sec)
    )
    start_sec = round(timestamps[matched_indices[0]], 2)
    end_sec = round(min(window.end_sec, timestamps[matched_indices[-1]] + step), 2)
    if end_sec <= start_sec:
        end_sec = round(min(window.end_sec, start_sec + 1.0), 2)

    conf = round(min(max(float(max_sim), 0.55), 0.99), 3)
    return GroundingResult(
        query=query_text,
        window_start_sec=window.start_sec,
        window_end_sec=window.end_sec,
        moments=[
            MatchedMoment(
                start_sec=start_sec,
                end_sec=end_sec,
                confidence=conf,
                action_verified=True,
                description=f"Verified '{query_text}' between {start_sec:.1f}s and {end_sec:.1f}s.",
            )
        ],
    )


async def ground_temporal_window(
    *,
    query_text: str,
    window: CoarseWindow,
    frame_bytes_list: list[bytes],
    settings: Settings,
    client: httpx.AsyncClient | None = None,
) -> GroundingResult:
    """Run Stage 3 VLM temporal grounding over a single shortlisted coarse window."""
    if settings.vlm_provider == "mock_test":
        return _mock_ground_window(query_text, window, frame_bytes_list)

    if settings.vlm_provider == "colab_worker":
        raise RuntimeError("colab_worker provider executes temporal grounding via pull worker")

    images_b64 = [base64.b64encode(b).decode("ascii") for b in frame_bytes_list]
    prompt = build_temporal_grounding_prompt(query_text, window)
    schema = GroundingResult.model_json_schema()

    if settings.vlm_provider == "ollama_local":
        raw = await _call_ollama_json(
            prompt=prompt,
            images_b64=images_b64,
            schema=schema,
            settings=settings,
            client=client,
        )
        return GroundingResult.model_validate(raw)

    if settings.vlm_provider == "openai_compatible":
        raw = await _call_openai_compat_json(
            prompt=prompt,
            images_b64=images_b64,
            schema=schema,
            schema_name="grounding_result",
            settings=settings,
            client=client,
        )
        return GroundingResult.model_validate(raw)

    raise ValueError(f"Unsupported VLM_PROVIDER: {settings.vlm_provider}")
