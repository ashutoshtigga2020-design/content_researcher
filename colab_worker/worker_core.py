"""Standalone Colab T4 pull-worker supporting Mode A (Atlas+R2) and Mode B (HTTP API).

Strict IP & Runtime Separation:
This module NEVER downloads video streams or invokes media downloaders.
It only claims already-extracted 768px JPEG keyframes, runs local Ollama VLM inference,
validates strict Pydantic JSON output (with 1 retry on malformed JSON), and submits verdicts.
"""

from __future__ import annotations

import base64
import json
import logging
import os
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

import httpx
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

WorkerMode = Literal["http_api", "atlas_r2"]
VisualStyle = Literal[
    "archival_real",
    "modern_real",
    "3d_or_ai_render",
    "slideshow_or_talking_head",
]
CommercialDecision = Literal["APPROVE", "MANUAL_REVIEW", "REJECT"]


class WorkerVLMVerdict(BaseModel):
    """Strict structured VLM verdict schema mirroring backend `VLMVerdict`."""

    topic_match_score: int = Field(ge=1, le=10)
    visual_style: VisualStyle
    detected_watermarks_or_logos: list[str] = Field(default_factory=list)
    suspected_ai_hoax: bool
    uploader_looks_legitimate: bool
    commercial_decision: CommercialDecision
    reason: str = Field(min_length=1)


class WorkerMatchedMoment(BaseModel):
    """Strict verified temporal interval returned by Stage 3 VLM grounding."""

    start_sec: float = Field(ge=0.0)
    end_sec: float = Field(ge=0.0)
    confidence: float = Field(ge=0.0, le=1.0)
    action_verified: bool
    description: str = Field(min_length=1)


class WorkerGroundingResult(BaseModel):
    """Strict structured VLM output for a single coarse temporal window."""

    query: str
    window_start_sec: float = Field(ge=0.0)
    window_end_sec: float = Field(ge=0.0)
    moments: list[WorkerMatchedMoment] = Field(default_factory=list)


class WorkerConfig(BaseModel):
    """Runtime configuration for the Colab VLM pull-worker."""

    mode: WorkerMode = "http_api"
    worker_id: str = "colab-t4-worker"
    batch_size: int = Field(default=5, ge=1, le=50)
    lease_seconds: int = Field(default=300, ge=30, le=3600)
    ollama_base_url: str = "http://127.0.0.1:11434"
    model_name: str = "qwen3.5:9b"

    # Mode B: HTTP API Polling
    api_base_url: str = "http://127.0.0.1:8000"
    worker_api_token: str = ""

    # Mode A: MongoDB Atlas + Cloudflare R2 Direct
    mongodb_uri: str = ""
    mongodb_db: str = "clipvault_local"
    r2_account_id: str = ""
    r2_access_key_id: str = ""
    r2_secret_access_key: str = ""
    r2_bucket_name: str = "clipvault-keyframes"

    @classmethod
    def from_env(cls) -> WorkerConfig:
        """Load worker settings from environment variables."""
        return cls(
            mode=os.environ.get("WORKER_MODE", "http_api"),  # type: ignore[arg-type]
            worker_id=os.environ.get("WORKER_ID", "colab-t4-worker"),
            batch_size=int(os.environ.get("WORKER_BATCH_SIZE", "5")),
            lease_seconds=int(os.environ.get("WORKER_LEASE_SECONDS", "300")),
            ollama_base_url=os.environ.get("OLLAMA_BASE_URL", "http://127.0.0.1:11434"),
            model_name=os.environ.get("VLM_MODEL_NAME", "qwen3.5:9b"),
            api_base_url=os.environ.get("CLIPVAULT_API_URL", "http://127.0.0.1:8000"),
            worker_api_token=os.environ.get("WORKER_API_TOKEN", ""),
            mongodb_uri=os.environ.get("MONGODB_URI", ""),
            mongodb_db=os.environ.get("MONGODB_DB", "clipvault_local"),
            r2_account_id=os.environ.get("R2_ACCOUNT_ID", ""),
            r2_access_key_id=os.environ.get("R2_ACCESS_KEY_ID", ""),
            r2_secret_access_key=os.environ.get("R2_SECRET_ACCESS_KEY", ""),
            r2_bucket_name=os.environ.get("R2_BUCKET_NAME", "clipvault-keyframes"),
        )


def build_worker_prompt(item: dict[str, Any]) -> str:
    """Build structured VLM triage prompt for a claimed candidate."""
    return (
        "You are a commercial-safety archival video screener.\n"
        f"Title: {item.get('title', '')}\n"
        f"Platform: {item.get('platform', '')}\n"
        f"Uploader: {item.get('uploader_name', '')} "
        f"(Trust Tier: {item.get('uploader_trust_tier', 'UNKNOWN')})\n"
        f"License: {item.get('normalized_license', 'UNKNOWN')}\n"
        f"Description: {str(item.get('description', ''))[:400]}\n\n"
        "Inspect the keyframes for TV/stock watermarks, AI-generated hoaxes, visual style, "
        "and commercial safety. Return ONLY valid JSON matching the schema."
    )


def _strip_fences(text: str) -> str:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        cleaned = "\n".join(lines).strip()
    return cleaned


async def infer_verdict_ollama(
    *,
    item: dict[str, Any],
    image_bytes_list: list[bytes],
    config: WorkerConfig,
    ollama_client: httpx.AsyncClient,
) -> WorkerVLMVerdict:
    """Call Ollama `/api/chat` and validate response with Pydantic (1 retry on malformed JSON)."""
    prompt = build_worker_prompt(item)
    images_b64 = [base64.b64encode(b).decode("ascii") for b in image_bytes_list]
    schema = WorkerVLMVerdict.model_json_schema()
    url = f"{config.ollama_base_url.rstrip('/')}/api/chat"

    last_exc: Exception | None = None
    for attempt in range(2):
        content_prompt = (
            prompt
            if attempt == 0
            else (
                f"{prompt}\n\nYour previous output was malformed JSON. "
                "Output ONLY valid JSON matching the required schema."
            )
        )
        resp = await ollama_client.post(
            url,
            json={
                "model": config.model_name,
                "stream": False,
                "format": schema,
                "messages": [
                    {
                        "role": "user",
                        "content": content_prompt,
                        "images": images_b64,
                    }
                ],
            },
        )
        resp.raise_for_status()
        raw_content = str(resp.json().get("message", {}).get("content", ""))
        try:
            parsed = json.loads(_strip_fences(raw_content))
            return WorkerVLMVerdict.model_validate(parsed)
        except Exception as exc:
            last_exc = exc
            logger.warning(
                "Malformed VLM JSON for candidate %s (attempt %d): %s",
                item.get("candidate_id"),
                attempt + 1,
                exc,
            )

    raise ValueError(f"VLM failed schema validation after retry: {last_exc}")


def build_grounding_prompt(query_text: str, window: dict[str, Any]) -> str:
    """Build temporal grounding prompt pairing dense chronological frames with `<seconds>` tags."""
    timestamps = window.get("dense_frame_timestamps", [])
    ts_tags = ", ".join(f"<{float(t):.1f}s>" for t in timestamps)
    return (
        "You are a temporal video grounding analyst.\n"
        f"Query: {query_text}\n"
        f"Window Range: [{float(window.get('start_sec', 0.0)):.2f}s, "
        f"{float(window.get('end_sec', 0.0)):.2f}s]\n"
        f"Chronological Frame Timestamps: {ts_tags}\n\n"
        "Inspect the frames in chronological order and output exact [start_sec, end_sec] "
        "intervals matching the query. Return ONLY valid JSON matching the schema."
    )


async def infer_grounding_ollama(
    *,
    query_text: str,
    window: dict[str, Any],
    image_bytes_list: list[bytes],
    config: WorkerConfig,
    ollama_client: httpx.AsyncClient,
) -> WorkerGroundingResult:
    """Call Ollama `/api/chat` for temporal grounding with 1 retry on malformed JSON."""
    prompt = build_grounding_prompt(query_text, window)
    images_b64 = [base64.b64encode(b).decode("ascii") for b in image_bytes_list]
    schema = WorkerGroundingResult.model_json_schema()
    url = f"{config.ollama_base_url.rstrip('/')}/api/chat"

    last_exc: Exception | None = None
    for attempt in range(2):
        content_prompt = (
            prompt
            if attempt == 0
            else (
                f"{prompt}\n\nYour previous output was malformed JSON. "
                "Output ONLY valid JSON matching the required GroundingResult schema."
            )
        )
        resp = await ollama_client.post(
            url,
            json={
                "model": config.model_name,
                "stream": False,
                "format": schema,
                "messages": [
                    {
                        "role": "user",
                        "content": content_prompt,
                        "images": images_b64,
                    }
                ],
            },
        )
        resp.raise_for_status()
        raw_content = str(resp.json().get("message", {}).get("content", ""))
        try:
            parsed = json.loads(_strip_fences(raw_content))
            return WorkerGroundingResult.model_validate(parsed)
        except Exception as exc:
            last_exc = exc
            logger.warning(
                "Malformed grounding JSON for query %r (attempt %d): %s",
                query_text,
                attempt + 1,
                exc,
            )

    raise ValueError(f"Grounding VLM failed schema validation after retry: {last_exc}")


async def run_http_grounding_once(
    config: WorkerConfig,
    *,
    api_client: httpx.AsyncClient | None = None,
    ollama_client: httpx.AsyncClient | None = None,
) -> int:
    """Run one claim -> fetch dense frames -> ground -> submit cycle for TEMPORAL_GROUNDING."""
    headers = {"Authorization": f"Bearer {config.worker_api_token}"}
    base_url = config.api_base_url.rstrip("/")

    close_api = api_client is None
    close_ollama = ollama_client is None
    api = api_client or httpx.AsyncClient(base_url=base_url, timeout=60.0)
    ollama = ollama_client or httpx.AsyncClient(timeout=180.0)

    try:
        claim_resp = await api.post(
            "/api/v1/workers/claim",
            json={
                "worker_id": config.worker_id,
                "task_type": "TEMPORAL_GROUNDING",
                "limit": config.batch_size,
                "lease_seconds": config.lease_seconds,
            },
            headers=headers,
        )
        claim_resp.raise_for_status()
        tasks = claim_resp.json().get("grounding_tasks", [])
        if not tasks:
            return 0

        submissions: list[dict[str, Any]] = []
        for task in tasks:
            window_results: list[dict[str, Any]] = []
            for window in task.get("coarse_windows", []):
                images: list[bytes] = []
                for key in window.get("dense_frame_keys", []):
                    img_resp = await api.get(f"/api/v1/candidates/keyframes/{key}")
                    if img_resp.status_code == 200:
                        images.append(img_resp.content)

                gr = await infer_grounding_ollama(
                    query_text=task["query_text"],
                    window=window,
                    image_bytes_list=images,
                    config=config,
                    ollama_client=ollama,
                )
                window_results.append(gr.model_dump())

            submissions.append(
                {
                    "query_id": task["query_id"],
                    "grounding_results": window_results,
                }
            )

        submit_resp = await api.post(
            "/api/v1/workers/submit",
            json={
                "worker_id": config.worker_id,
                "task_type": "TEMPORAL_GROUNDING",
                "grounding_submissions": submissions,
            },
            headers=headers,
        )
        submit_resp.raise_for_status()
        return int(submit_resp.json().get("processed", 0))
    finally:
        if close_api:
            await api.aclose()
        if close_ollama:
            await ollama.aclose()


async def run_http_grounding_until_drained(
    config: WorkerConfig,
    *,
    api_client: httpx.AsyncClient | None = None,
    ollama_client: httpx.AsyncClient | None = None,
    max_batches: int = 100,
) -> int:
    """Drain all queued TEMPORAL_GROUNDING tasks cleanly."""
    total = 0
    for _ in range(max_batches):
        processed = await run_http_grounding_once(
            config,
            api_client=api_client,
            ollama_client=ollama_client,
        )
        if processed == 0:
            break
        total += processed
    return total


async def run_http_worker_once(
    config: WorkerConfig,
    *,
    api_client: httpx.AsyncClient | None = None,
    ollama_client: httpx.AsyncClient | None = None,
) -> int:
    """Run one claim -> fetch keyframes -> infer -> submit cycle over HTTP API (Mode B)."""
    headers = {"Authorization": f"Bearer {config.worker_api_token}"}
    base_url = config.api_base_url.rstrip("/")

    close_api = api_client is None
    close_ollama = ollama_client is None
    api = api_client or httpx.AsyncClient(base_url=base_url, timeout=60.0)
    ollama = ollama_client or httpx.AsyncClient(timeout=180.0)

    try:
        claim_resp = await api.post(
            "/api/v1/workers/claim",
            json={
                "worker_id": config.worker_id,
                "limit": config.batch_size,
                "lease_seconds": config.lease_seconds,
            },
            headers=headers,
        )
        claim_resp.raise_for_status()
        claimed = claim_resp.json().get("claimed", [])
        if not claimed:
            return 0

        submissions: list[dict[str, Any]] = []
        for item in claimed:
            images: list[bytes] = []
            for key in item.get("keyframe_keys", []):
                img_resp = await api.get(f"/api/v1/candidates/keyframes/{key}")
                if img_resp.status_code == 200:
                    images.append(img_resp.content)

            verdict = await infer_verdict_ollama(
                item=item,
                image_bytes_list=images,
                config=config,
                ollama_client=ollama,
            )
            submissions.append(
                {
                    "candidate_id": item["candidate_id"],
                    "verdict": verdict.model_dump(),
                }
            )

        submit_resp = await api.post(
            "/api/v1/workers/submit",
            json={"worker_id": config.worker_id, "results": submissions},
            headers=headers,
        )
        submit_resp.raise_for_status()
        return int(submit_resp.json().get("processed", 0))
    finally:
        if close_api:
            await api.aclose()
        if close_ollama:
            await ollama.aclose()


async def run_http_worker_until_drained(
    config: WorkerConfig,
    *,
    api_client: httpx.AsyncClient | None = None,
    ollama_client: httpx.AsyncClient | None = None,
    max_batches: int = 100,
) -> int:
    """Drain the remote HTTP worker queue cleanly and return total processed count."""
    total = 0
    for _ in range(max_batches):
        processed = await run_http_worker_once(
            config,
            api_client=api_client,
            ollama_client=ollama_client,
        )
        if processed == 0:
            break
        total += processed
    return total


def _resolve_status_mode_a(verdict: WorkerVLMVerdict, trust_tier: str) -> str:
    """Mirror backend hard trust ceiling and watermark/hoax rejection in Mode A."""
    if verdict.detected_watermarks_or_logos or verdict.suspected_ai_hoax:
        return "VLM_REJECTED"
    if verdict.commercial_decision == "APPROVE":
        return "MANUAL_REVIEW" if trust_tier == "UNKNOWN" else "VLM_APPROVED"
    if verdict.commercial_decision == "MANUAL_REVIEW":
        return "MANUAL_REVIEW"
    return "VLM_REJECTED"


async def run_atlas_r2_worker_until_drained(
    config: WorkerConfig,
    *,
    ollama_client: httpx.AsyncClient | None = None,
    max_batches: int = 100,
) -> int:
    """Mode A direct MongoDB Atlas + Cloudflare R2 pull-worker loop."""
    import boto3
    from pymongo import ASCENDING, AsyncMongoClient, ReturnDocument

    client: AsyncMongoClient[dict[str, Any]] = AsyncMongoClient(
        config.mongodb_uri, tz_aware=True
    )
    db = client[config.mongodb_db]
    s3 = boto3.client(
        "s3",
        endpoint_url=f"https://{config.r2_account_id}.r2.cloudflarestorage.com",
        aws_access_key_id=config.r2_access_key_id,
        aws_secret_access_key=config.r2_secret_access_key,
        region_name="auto",
    )

    close_ollama = ollama_client is None
    ollama = ollama_client or httpx.AsyncClient(timeout=180.0)
    total = 0
    try:
        for _ in range(max_batches):
            claimed_docs: list[dict[str, Any]] = []
            for _ in range(config.batch_size):
                now = datetime.now(UTC)
                expires = now + timedelta(seconds=config.lease_seconds)
                doc = await db["video_candidates"].find_one_and_update(
                    {
                        "$or": [
                            {"pipeline_status": "READY_FOR_VLM"},
                            {
                                "pipeline_status": "VLM_IN_PROGRESS",
                                "lease_expires_at": {"$lte": now},
                            },
                        ]
                    },
                    {
                        "$set": {
                            "pipeline_status": "VLM_IN_PROGRESS",
                            "lease_owner": config.worker_id,
                            "lease_expires_at": expires,
                            "updated_at": now,
                        }
                    },
                    sort=[("created_at", ASCENDING)],
                    return_document=ReturnDocument.AFTER,
                )
                if doc is None:
                    break
                claimed_docs.append(doc)

            if not claimed_docs:
                break

            for doc in claimed_docs:
                images: list[bytes] = []
                for key in doc.get("keyframe_keys", []):
                    obj = s3.get_object(Bucket=config.r2_bucket_name, Key=key)
                    images.append(bytes(obj["Body"].read()))

                item = {
                    "candidate_id": doc["_id"],
                    "title": doc.get("title", ""),
                    "platform": doc.get("platform", ""),
                    "uploader_name": doc.get("uploader_name", ""),
                    "uploader_trust_tier": doc.get("uploader_trust_tier", "UNKNOWN"),
                    "normalized_license": doc.get("normalized_license", "UNKNOWN"),
                    "description": doc.get("description", ""),
                }
                verdict = await infer_verdict_ollama(
                    item=item,
                    image_bytes_list=images,
                    config=config,
                    ollama_client=ollama,
                )
                final_status = _resolve_status_mode_a(
                    verdict, str(doc.get("uploader_trust_tier", "UNKNOWN"))
                )
                await db["video_candidates"].update_one(
                    {"_id": doc["_id"], "lease_owner": config.worker_id},
                    {
                        "$set": {
                            "pipeline_status": final_status,
                            "vlm_verdict": verdict.model_dump(),
                            "lease_owner": None,
                            "lease_expires_at": None,
                            "updated_at": datetime.now(UTC),
                        }
                    },
                )
                total += 1
        return total
    finally:
        await client.close()
        if close_ollama:
            await ollama.aclose()


async def run_worker(config: WorkerConfig | None = None) -> int:
    """Entrypoint draining both COPYRIGHT_TRIAGE and TEMPORAL_GROUNDING queues."""
    cfg = config or WorkerConfig.from_env()
    if cfg.mode == "atlas_r2":
        return await run_atlas_r2_worker_until_drained(cfg)
    triage_count = await run_http_worker_until_drained(cfg)
    grounding_count = await run_http_grounding_until_drained(cfg)
    return triage_count + grounding_count
