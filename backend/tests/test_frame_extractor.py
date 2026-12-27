"""Integration tests for LocalDiskStorage, real-ffmpeg frame extraction, and jobs/candidates API."""

import io
from pathlib import Path

import pytest
from httpx import AsyncClient
from PIL import Image

from app.core.storage import LocalDiskStorage
from app.services.frame_extractor import (
    compute_seek_timestamps,
    extract_keyframes_ffmpeg,
    probe_duration,
)


async def test_local_disk_storage_roundtrip_and_path_traversal_guard(tmp_path: Path) -> None:
    """LocalDiskStorage persists/reads bytes and blocks path traversal."""
    storage = LocalDiskStorage(tmp_path)
    saved_key = await storage.put_bytes("cand1/frame_1.jpg", b"jpeg-data")
    assert saved_key == "cand1/frame_1.jpg"
    assert await storage.exists(saved_key) is True
    assert await storage.get_bytes(saved_key) == b"jpeg-data"
    assert storage.public_url(saved_key) == "/api/v1/candidates/keyframes/cand1/frame_1.jpg"

    with pytest.raises(ValueError):
        await storage.put_bytes("../../escape.jpg", b"bad")


async def test_real_ffmpeg_synthetic_mp4_extracts_four_valid_768px_jpegs(
    synthetic_mp4: Path,
    tmp_path: Path,
) -> None:
    """Generate a real 6s 1280x720 MP4 via ffmpeg and extract 4 valid JPEGs <= 768px wide."""
    duration = await probe_duration(str(synthetic_mp4))
    assert duration is not None
    assert 5.5 <= duration <= 6.5

    timestamps = compute_seek_timestamps(duration, count=4)
    assert len(timestamps) == 4
    assert timestamps == sorted(timestamps)

    storage = LocalDiskStorage(tmp_path / "storage")
    keys = await extract_keyframes_ffmpeg(
        str(synthetic_mp4),
        storage,
        candidate_id="synth-cand-1",
        count=4,
        max_width=768,
    )
    assert len(keys) == 4

    for key in keys:
        assert await storage.exists(key)
        raw = await storage.get_bytes(key)
        assert len(raw) > 500
        with Image.open(io.BytesIO(raw)) as img:
            assert img.format == "JPEG"
            assert img.width <= 768
            assert img.height > 0


async def test_jobs_pipeline_candidates_and_keyframes_api(api_client: AsyncClient) -> None:
    """End-to-end test of POST /jobs -> GET /jobs/{id} -> GET /candidates -> keyframes -> review."""
    preview = await api_client.get(
        "/api/v1/jobs/expand-preview", params={"topic": "Tasmanian tiger"}
    )
    assert preview.status_code == 200
    assert "Thylacinus cynocephalus" in preview.json()["expanded_queries"]

    create_resp = await api_client.post(
        "/api/v1/jobs",
        json={
            "topic": "Tasmanian tiger",
            "sources": ["wikimedia", "internet_archive", "youtube_cc"],
            "commercial_only": True,
            "orientation": "landscape",
        },
    )
    assert create_resp.status_code == 201
    job_id = create_resp.json()["_id"]

    job_resp = await api_client.get(f"/api/v1/jobs/{job_id}")
    assert job_resp.status_code == 200
    job_data = job_resp.json()
    assert job_data["counts"]["discovered"] == 4
    assert job_data["counts"]["rule_rejected"] == 1  # CC BY-NC item rejected in Stage 2
    assert job_data["status"] in ("AWAITING_VLM", "COMPLETED")

    list_resp = await api_client.get("/api/v1/candidates", params={"job_id": job_id})
    assert list_resp.status_code == 200
    candidates = list_resp.json()
    assert len(candidates) == 4

    # Legally cleared candidates must have 4 servable JPEG keyframes
    cleared = [c for c in candidates if c["pipeline_status"] != "RULE_REJECTED"]
    assert len(cleared) == 3
    for cand in cleared:
        assert len(cand["keyframe_keys"]) == 4
        img_resp = await api_client.get(f"/api/v1/candidates/keyframes/{cand['keyframe_keys'][0]}")
        assert img_resp.status_code == 200
        assert img_resp.headers["content-type"] == "image/jpeg"
        with Image.open(io.BytesIO(img_resp.content)) as img:
            assert img.width <= 768

    # Human review update persists to MongoDB and updates job counts
    target_id = cleared[0]["_id"]
    review_resp = await api_client.patch(
        f"/api/v1/candidates/{target_id}/review",
        json={"decision": "HUMAN_VERIFIED", "human_notes": "Clean archival shot"},
    )
    assert review_resp.status_code == 200
    assert review_resp.json()["pipeline_status"] == "HUMAN_VERIFIED"
    assert review_resp.json()["human_notes"] == "Clean archival shot"

    updated_job = (await api_client.get(f"/api/v1/jobs/{job_id}")).json()
    assert updated_job["counts"]["human_verified"] == 1
