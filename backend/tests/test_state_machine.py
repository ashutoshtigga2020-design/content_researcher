"""Integration tests for MongoDB indexes, idempotent upsert, lease queue, and trust ceiling."""

import asyncio
from datetime import timedelta

from httpx import AsyncClient

from app.core.db import API_QUERY_CACHE_TTL_SECONDS, DatabaseManager
from app.models.candidate import VideoCandidate, VLMVerdict
from app.models.job import SearchJob, utc_now
from app.services.lease_queue import (
    claim_batch,
    heartbeat_lease,
    submit_verdict,
    upsert_candidate,
)
from tests.conftest import TEST_WORKER_TOKEN


def _make_candidate(
    *,
    platform: str = "wikimedia",
    source_id: str = "file_001",
    trust_tier: str = "INSTITUTIONAL",
    pipeline_status: str = "READY_FOR_VLM",
) -> VideoCandidate:
    return VideoCandidate(
        platform=platform,  # type: ignore[arg-type]
        source_id=source_id,
        source_url=f"https://example.org/{platform}/{source_id}",
        title=f"Archival footage {source_id}",
        description="Public domain archival clip",
        uploader_name="National Film and Sound Archive",
        uploader_trust_tier=trust_tier,  # type: ignore[arg-type]
        raw_license="Public Domain",
        normalized_license="PUBLIC_DOMAIN",
        pipeline_status=pipeline_status,  # type: ignore[arg-type]
        keyframe_keys=[f"{source_id}/frame_1.jpg", f"{source_id}/frame_2.jpg"],
    )


async def test_mandatory_indexes_created(db_manager: DatabaseManager) -> None:
    """Verify all mandatory indexes on video_candidates and api_query_cache."""
    cand_indexes = await db_manager.video_candidates.index_information()
    assert "uniq_platform_source_id" in cand_indexes
    assert cand_indexes["uniq_platform_source_id"]["unique"] is True
    assert cand_indexes["uniq_platform_source_id"]["key"] == [
        ("platform", 1),
        ("source_id", 1),
    ]
    assert "idx_queue_status_lease" in cand_indexes
    assert cand_indexes["idx_queue_status_lease"]["key"] == [
        ("pipeline_status", 1),
        ("lease_expires_at", 1),
    ]
    assert "idx_job_ids" in cand_indexes

    cache_indexes = await db_manager.api_query_cache.index_information()
    assert "uniq_cache_key" in cache_indexes
    assert cache_indexes["uniq_cache_key"]["unique"] is True
    assert "ttl_created_at_7d" in cache_indexes
    assert cache_indexes["ttl_created_at_7d"]["expireAfterSeconds"] == API_QUERY_CACHE_TTL_SECONDS


async def test_health_endpoint(api_client: AsyncClient) -> None:
    """Verify GET /api/v1/health reports MongoDB and storage readiness."""
    resp = await api_client.get("/api/v1/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["database"] == "ok"
    assert body["storage_ready"] is True


async def test_idempotent_upsert_prevents_duplicates(db_manager: DatabaseManager) -> None:
    """Upserting the same (platform, source_id) across 2 jobs merges job_ids without duplicating."""
    c1 = _make_candidate(platform="wikimedia", source_id="thylacine_1933")
    c2 = _make_candidate(platform="wikimedia", source_id="thylacine_1933")

    persisted_1, created_1 = await upsert_candidate(db_manager, c1, job_id="job-1")
    persisted_2, created_2 = await upsert_candidate(db_manager, c2, job_id="job-2")

    assert created_1 is True
    assert created_2 is False
    assert persisted_1.id == persisted_2.id
    assert sorted(persisted_2.job_ids) == ["job-1", "job-2"]

    total_docs = await db_manager.video_candidates.count_documents({})
    assert total_docs == 1


async def test_concurrent_claims_never_double_lease(api_client: AsyncClient) -> None:
    """Concurrent /workers/claim calls must never lease the same candidate twice."""
    db: DatabaseManager = api_client._transport.app.state.db  # type: ignore[union-attr]
    for idx in range(10):
        cand = _make_candidate(source_id=f"clip_{idx}", pipeline_status="READY_FOR_VLM")
        await upsert_candidate(db, cand, job_id="job-concurrent")

    headers = {"Authorization": f"Bearer {TEST_WORKER_TOKEN}"}

    async def worker_call(worker_num: int) -> list[str]:
        resp = await api_client.post(
            "/api/v1/workers/claim",
            json={"worker_id": f"worker-{worker_num}", "limit": 5},
            headers=headers,
        )
        assert resp.status_code == 200
        return [item["candidate_id"] for item in resp.json()["claimed"]]

    batches = await asyncio.gather(*(worker_call(i) for i in range(6)))
    all_claimed = [cid for batch in batches for cid in batch]

    assert len(all_claimed) == 10
    assert len(set(all_claimed)) == 10


async def test_expired_lease_recovery(db_manager: DatabaseManager) -> None:
    """A stalled VLM_IN_PROGRESS item with expired lease_expires_at is recovered by next claim."""
    cand = _make_candidate(source_id="stalled_clip", pipeline_status="READY_FOR_VLM")
    persisted, _ = await upsert_candidate(db_manager, cand, job_id="job-recovery")

    claimed_1 = await claim_batch(db_manager, worker_id="dead-worker", limit=5, lease_seconds=60)
    assert len(claimed_1) == 1
    assert claimed_1[0].id == persisted.id

    # Heartbeat works for active owner and fails for wrong owner
    assert (
        await heartbeat_lease(db_manager, persisted.id, "dead-worker", lease_seconds=60)
        is True
    )
    assert (
        await heartbeat_lease(db_manager, persisted.id, "other-worker", lease_seconds=60)
        is False
    )

    # Simulate worker crash by backdating lease_expires_at into the past
    expired_time = utc_now() - timedelta(seconds=10)
    await db_manager.video_candidates.update_one(
        {"_id": persisted.id},
        {"$set": {"lease_expires_at": expired_time}},
    )

    claimed_2 = await claim_batch(
        db_manager, worker_id="recovery-worker", limit=5, lease_seconds=300
    )
    assert len(claimed_2) == 1
    assert claimed_2[0].id == persisted.id
    assert claimed_2[0].lease_owner == "recovery-worker"


async def test_uploader_trust_ceiling_and_watermark_enforcement(
    api_client: AsyncClient,
) -> None:
    """UNKNOWN uploaders must NEVER reach VLM_APPROVED; watermarks/AI hoaxes force VLM_REJECTED."""
    db: DatabaseManager = api_client._transport.app.state.db  # type: ignore[union-attr]
    job = SearchJob(topic="Tasmanian tiger", status="AWAITING_VLM")
    await db.search_jobs.insert_one(job.model_dump(by_alias=True))

    unknown_cand, _ = await upsert_candidate(
        db,
        _make_candidate(platform="youtube_cc", source_id="yt_unknown", trust_tier="UNKNOWN"),
        job_id=job.id,
    )
    inst_cand, _ = await upsert_candidate(
        db,
        _make_candidate(platform="wikimedia", source_id="wm_inst", trust_tier="INSTITUTIONAL"),
        job_id=job.id,
    )
    watermark_cand, _ = await upsert_candidate(
        db,
        _make_candidate(platform="wikimedia", source_id="wm_wm", trust_tier="INSTITUTIONAL"),
        job_id=job.id,
    )
    hoax_cand, _ = await upsert_candidate(
        db,
        _make_candidate(platform="pexels", source_id="px_hoax", trust_tier="VERIFIED_STOCK"),
        job_id=job.id,
    )

    headers = {"Authorization": f"Bearer {TEST_WORKER_TOKEN}"}
    claim_resp = await api_client.post(
        "/api/v1/workers/claim",
        json={"worker_id": "colab-t4-1", "limit": 10},
        headers=headers,
    )
    assert claim_resp.status_code == 200
    assert len(claim_resp.json()["claimed"]) == 4

    approve_clean = VLMVerdict(
        topic_match_score=9,
        visual_style="archival_real",
        detected_watermarks_or_logos=[],
        suspected_ai_hoax=False,
        uploader_looks_legitimate=True,
        commercial_decision="APPROVE",
        reason="Authentic archival clip",
    )
    approve_with_watermark = VLMVerdict(
        topic_match_score=8,
        visual_style="archival_real",
        detected_watermarks_or_logos=["Getty Images"],
        suspected_ai_hoax=False,
        uploader_looks_legitimate=True,
        commercial_decision="APPROVE",
        reason="Has watermark bug",
    )
    approve_with_hoax = VLMVerdict(
        topic_match_score=7,
        visual_style="3d_or_ai_render",
        detected_watermarks_or_logos=[],
        suspected_ai_hoax=True,
        uploader_looks_legitimate=True,
        commercial_decision="APPROVE",
        reason="Suspected AI generation",
    )

    submit_resp = await api_client.post(
        "/api/v1/workers/submit",
        json={
            "worker_id": "colab-t4-1",
            "results": [
                {"candidate_id": unknown_cand.id, "verdict": approve_clean.model_dump()},
                {"candidate_id": inst_cand.id, "verdict": approve_clean.model_dump()},
                {"candidate_id": watermark_cand.id, "verdict": approve_with_watermark.model_dump()},
                {"candidate_id": hoax_cand.id, "verdict": approve_with_hoax.model_dump()},
            ],
        },
        headers=headers,
    )
    assert submit_resp.status_code == 200
    body = submit_resp.json()
    assert body["processed"] == 4
    statuses = {r["candidate_id"]: r["final_status"] for r in body["results"]}

    # Hard invariant checks
    assert statuses[unknown_cand.id] == "MANUAL_REVIEW"
    assert statuses[inst_cand.id] == "VLM_APPROVED"
    assert statuses[watermark_cand.id] == "VLM_REJECTED"
    assert statuses[hoax_cand.id] == "VLM_REJECTED"

    # Verify MongoDB state & job auto-completion
    unknown_doc = await db.video_candidates.find_one({"_id": unknown_cand.id})
    assert unknown_doc is not None
    assert unknown_doc["pipeline_status"] == "MANUAL_REVIEW"
    assert unknown_doc["lease_owner"] is None
    assert unknown_doc["lease_expires_at"] is None

    job_doc = await db.search_jobs.find_one({"_id": job.id})
    assert job_doc is not None
    assert job_doc["status"] == "COMPLETED"
    assert job_doc["counts"]["manual_review"] == 1
    assert job_doc["counts"]["vlm_approved"] == 1
    assert job_doc["counts"]["vlm_rejected"] == 2


async def test_worker_auth_enforced(api_client: AsyncClient) -> None:
    """Worker endpoints reject missing or wrong bearer tokens with 401."""
    r1 = await api_client.post("/api/v1/workers/claim", json={"worker_id": "w1"})
    assert r1.status_code == 401

    r2 = await api_client.post(
        "/api/v1/workers/claim",
        json={"worker_id": "w1"},
        headers={"Authorization": "Bearer wrong-token"},
    )
    assert r2.status_code == 401


async def test_submit_rejects_wrong_lease_owner(db_manager: DatabaseManager) -> None:
    """A worker cannot submit a verdict for a candidate leased by another worker."""
    cand, _ = await upsert_candidate(
        db_manager,
        _make_candidate(source_id="owned_clip"),
        job_id="job-owner",
    )
    await claim_batch(db_manager, worker_id="worker-A", limit=1)

    verdict = VLMVerdict(
        topic_match_score=8,
        visual_style="archival_real",
        detected_watermarks_or_logos=[],
        suspected_ai_hoax=False,
        uploader_looks_legitimate=True,
        commercial_decision="APPROVE",
        reason="Looks good",
    )
    res = await submit_verdict(db_manager, cand.id, "worker-B", verdict)
    assert res.accepted is False
    assert res.error is not None
