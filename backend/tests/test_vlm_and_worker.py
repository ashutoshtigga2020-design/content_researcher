"""Tests for VLM adapters, inline pipeline triage, Colab worker dry-run, and notebook schema."""

import json
import sys

import httpx
import respx
from httpx import ASGITransport, AsyncClient

from app.core.config import REPO_ROOT, Settings
from app.models.candidate import VideoCandidate
from app.services.vlm_engine import evaluate_candidate_vlm
from tests.conftest import TEST_WORKER_TOKEN

# Make repo root importable so `colab_worker.worker_core` can be tested directly
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from colab_worker.worker_core import WorkerConfig, run_http_worker_until_drained  # noqa: E402


def _sample_candidate(
    *,
    title: str = "Thylacine 1933 Archival Film",
    trust_tier: str = "INSTITUTIONAL",
) -> VideoCandidate:
    return VideoCandidate(
        platform="wikimedia",
        source_id="wm_vlm_1",
        source_url="https://commons.wikimedia.org/wiki/File:Thylacine.webm",
        title=title,
        description="Historic archival footage",
        uploader_name="National Film and Sound Archive",
        uploader_trust_tier=trust_tier,  # type: ignore[arg-type]
        raw_license="Public Domain",
        normalized_license="PUBLIC_DOMAIN",
    )


async def test_mock_test_vlm_adapter_handles_clean_watermark_and_hoax(
    test_settings: Settings,
) -> None:
    """mock_test provider approves clean clips and rejects [WATERMARK] and [AI_HOAX]."""
    clean = await evaluate_candidate_vlm(
        _sample_candidate(title="Thylacine 1933"),
        "Tasmanian tiger",
        [b"img"],
        test_settings,
    )
    assert clean.commercial_decision == "APPROVE"
    assert clean.detected_watermarks_or_logos == []
    assert clean.suspected_ai_hoax is False

    watermarked = await evaluate_candidate_vlm(
        _sample_candidate(title="Thylacine [WATERMARK] Broadcast"),
        "Tasmanian tiger",
        [b"img"],
        test_settings,
    )
    assert watermarked.commercial_decision == "REJECT"
    assert len(watermarked.detected_watermarks_or_logos) >= 1

    hoax = await evaluate_candidate_vlm(
        _sample_candidate(title="Thylacine [AI_HOAX] Sighting 2026"),
        "Tasmanian tiger",
        [b"img"],
        test_settings,
    )
    assert hoax.commercial_decision == "REJECT"
    assert hoax.suspected_ai_hoax is True


@respx.mock
async def test_ollama_local_adapter_retries_malformed_json(
    test_settings: Settings,
) -> None:
    """ollama_local retries once on malformed JSON and validates strict VLMVerdict schema."""
    ollama_settings = test_settings.model_copy(
        update={
            "vlm_provider": "ollama_local",
            "ollama_base_url": "http://ollama.local:11434",
            "vlm_model_name": "qwen3.5:9b",
        }
    )

    valid_json = json.dumps(
        {
            "topic_match_score": 9,
            "visual_style": "archival_real",
            "detected_watermarks_or_logos": [],
            "suspected_ai_hoax": False,
            "uploader_looks_legitimate": True,
            "commercial_decision": "APPROVE",
            "reason": "Genuine 1933 film reel.",
        }
    )
    route = respx.post("http://ollama.local:11434/api/chat").mock(
        side_effect=[
            httpx.Response(200, json={"message": {"content": "NOT VALID JSON {"}}),
            httpx.Response(200, json={"message": {"content": valid_json}}),
        ]
    )

    verdict = await evaluate_candidate_vlm(
        _sample_candidate(),
        "Tasmanian tiger",
        [b"fake-jpeg-bytes"],
        ollama_settings,
    )
    assert route.call_count == 2
    assert verdict.commercial_decision == "APPROVE"
    assert verdict.topic_match_score == 9


@respx.mock
async def test_openai_compatible_adapter_parses_structured_json(
    test_settings: Settings,
) -> None:
    """openai_compatible adapter posts multimodal image_url payload and validates VLMVerdict."""
    oa_settings = test_settings.model_copy(
        update={
            "vlm_provider": "openai_compatible",
            "openai_compat_base_url": "https://vlm.example.test/v1",
            "openai_compat_api_key": "sk-test",
            "openai_compat_model": "qwen-vl",
        }
    )
    valid_json = json.dumps(
        {
            "topic_match_score": 8,
            "visual_style": "modern_real",
            "detected_watermarks_or_logos": ["StockLogo"],
            "suspected_ai_hoax": False,
            "uploader_looks_legitimate": True,
            "commercial_decision": "REJECT",
            "reason": "Watermark visible in bottom-right corner.",
        }
    )
    route = respx.post("https://vlm.example.test/v1/chat/completions").mock(
        return_value=httpx.Response(
            200,
            json={"choices": [{"message": {"content": valid_json}}]},
        )
    )

    verdict = await evaluate_candidate_vlm(
        _sample_candidate(),
        "Tasmanian tiger",
        [b"fake-jpeg"],
        oa_settings,
    )
    assert route.call_count == 1
    assert verdict.detected_watermarks_or_logos == ["StockLogo"]
    assert verdict.commercial_decision == "REJECT"


async def test_inline_mock_vlm_pipeline_enforces_trust_ceiling(
    api_client: AsyncClient,
) -> None:
    """Full job with VLM_PROVIDER=mock_test maps UNKNOWN->MANUAL_REVIEW, WATERMARK->VLM_REJECTED."""
    create_resp = await api_client.post(
        "/api/v1/jobs",
        json={
            "topic": "Tasmanian tiger",
            "sources": ["wikimedia", "internet_archive", "youtube_cc"],
            "commercial_only": True,
        },
    )
    assert create_resp.status_code == 201
    job_id = create_resp.json()["_id"]

    job = (await api_client.get(f"/api/v1/jobs/{job_id}")).json()
    assert job["status"] == "COMPLETED"
    assert job["counts"]["rule_rejected"] == 1
    assert job["counts"]["vlm_approved"] == 1
    assert job["counts"]["manual_review"] == 1
    assert job["counts"]["vlm_rejected"] == 1

    cands = (await api_client.get("/api/v1/candidates", params={"job_id": job_id})).json()
    by_platform = {
        (c["platform"], c["uploader_trust_tier"]): c["pipeline_status"]
        for c in cands
        if c["pipeline_status"] != "RULE_REJECTED"
    }
    assert by_platform[("wikimedia", "INSTITUTIONAL")] == "VLM_APPROVED"
    assert by_platform[("youtube_cc", "UNKNOWN")] == "MANUAL_REVIEW"
    assert by_platform[("internet_archive", "INSTITUTIONAL")] == "VLM_REJECTED"


async def test_colab_worker_core_dry_run_against_fastapi_server(
    test_settings: Settings,
) -> None:
    """Dry-run colab_worker/worker_core.py Mode B against FastAPI with mocked Ollama + retry."""
    from asgi_lifespan import LifespanManager

    from app.main import create_app

    colab_settings = test_settings.model_copy(update={"vlm_provider": "colab_worker"})
    app = create_app(colab_settings)

    async with LifespanManager(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as api_client:
            # Launch job in colab_worker mode -> candidates pause in READY_FOR_VLM
            resp = await api_client.post(
                "/api/v1/jobs",
                json={
                    "topic": "Tasmanian tiger",
                    "sources": ["wikimedia", "youtube_cc"],
                    "commercial_only": True,
                },
            )
            assert resp.status_code == 201
            job_id = resp.json()["_id"]

            job_before = (await api_client.get(f"/api/v1/jobs/{job_id}")).json()
            assert job_before["status"] == "AWAITING_VLM"
            assert job_before["counts"]["ready_for_vlm"] == 2

            # Mock Ollama transport: first response malformed JSON -> triggers retry -> valid JSON
            call_counter = {"n": 0}

            def ollama_handler(request: httpx.Request) -> httpx.Response:
                call_counter["n"] += 1
                if call_counter["n"] == 1:
                    return httpx.Response(200, json={"message": {"content": "{bad json"}})
                return httpx.Response(
                    200,
                    json={
                        "message": {
                            "content": json.dumps(
                                {
                                    "topic_match_score": 9,
                                    "visual_style": "archival_real",
                                    "detected_watermarks_or_logos": [],
                                    "suspected_ai_hoax": False,
                                    "uploader_looks_legitimate": True,
                                    "commercial_decision": "APPROVE",
                                    "reason": "Dry-run Colab T4 approval",
                                }
                            )
                        }
                    },
                )

            ollama_client = httpx.AsyncClient(transport=httpx.MockTransport(ollama_handler))
            try:
                cfg = WorkerConfig(
                    mode="http_api",
                    worker_id="colab-dry-run",
                    batch_size=5,
                    api_base_url="http://testserver",
                    worker_api_token=TEST_WORKER_TOKEN,
                    ollama_base_url="http://mock-ollama:11434",
                )
                processed = await run_http_worker_until_drained(
                    cfg,
                    api_client=api_client,
                    ollama_client=ollama_client,
                )
            finally:
                await ollama_client.aclose()

            assert processed == 2
            assert call_counter["n"] == 3  # 1 malformed + 1 retry + 1 second candidate

            job_after = (await api_client.get(f"/api/v1/jobs/{job_id}")).json()
            assert job_after["status"] == "COMPLETED"
            assert job_after["counts"]["vlm_approved"] == 1
            assert job_after["counts"]["manual_review"] == 1
        await app.state.db.db.client.drop_database(colab_settings.mongodb_db)


def test_colab_notebook_valid_json_and_zero_ytdlp_separation() -> None:
    """Validate vlm_worker.ipynb is valid nbformat v4 JSON and colab_worker never uses yt-dlp."""
    notebook_path = REPO_ROOT / "colab_worker" / "vlm_worker.ipynb"
    worker_path = REPO_ROOT / "colab_worker" / "worker_core.py"

    nb = json.loads(notebook_path.read_text(encoding="utf-8"))
    assert nb["nbformat"] == 4
    assert isinstance(nb["cells"], list) and len(nb["cells"]) >= 4

    for path in (notebook_path, worker_path):
        content = path.read_text(encoding="utf-8").lower()
        assert "yt-dlp" not in content and "yt_dlp" not in content
