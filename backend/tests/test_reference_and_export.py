"""Integration tests for Reels/Shorts Reference Tracer and Verified Attribution Exporter."""

import io
from pathlib import Path

import httpx
import respx
from httpx import AsyncClient
from PIL import Image

from app.core.db import DatabaseManager
from app.models.candidate import VideoCandidate
from app.models.job import SearchJob
from app.services.lease_queue import upsert_candidate


def _make_sample_png() -> bytes:
    img = Image.new("RGB", (320, 180), color=(42, 64, 88))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


async def test_reference_tracer_analyzes_screenshot_and_spawns_open_archive_job(
    api_client: AsyncClient,
) -> None:
    """POST /api/v1/reference/trace analyzes PNG and launches Wikimedia + IA job."""
    png_bytes = _make_sample_png()
    resp = await api_client.post(
        "/api/v1/reference/trace",
        files={"file": ("tasmanian_tiger_reel.png", png_bytes, "image/png")},
    )
    assert resp.status_code == 201
    body = resp.json()
    assert body["job_id"]
    analysis = body["trace_analysis"]
    assert analysis["identified_subject"]
    assert len(analysis["search_queries"]) >= 1

    # Verify spawned job is strictly restricted to wikimedia & internet_archive
    job_resp = await api_client.get(f"/api/v1/jobs/{body['job_id']}")
    assert job_resp.status_code == 200
    job = job_resp.json()
    assert sorted(job["sources"]) == ["internet_archive", "wikimedia"]
    assert job["commercial_only"] is True
    assert job["status"] == "COMPLETED"


async def test_exporter_downloads_clips_tolerates_failures_and_writes_youtube_credits(
    api_client: AsyncClient,
) -> None:
    """POST /exports/{job_id} downloads verified clips, writes manifest.json + 4-field credits."""
    db: DatabaseManager = api_client._transport.app.state.db  # type: ignore[union-attr]

    job = SearchJob(topic="Tasmanian tiger", sources=["wikimedia", "internet_archive"])
    await db.search_jobs.insert_one(job.model_dump(by_alias=True))

    good_cand = VideoCandidate(
        platform="wikimedia",
        source_id="wm_export_good",
        source_url="https://commons.wikimedia.org/wiki/File:Thylacine_1933.webm",
        stream_url="https://media.example.test/thylacine_1933.mp4",
        title="Thylacine 1933 Archival Film",
        uploader_name="National Film and Sound Archive",
        uploader_trust_tier="INSTITUTIONAL",
        raw_license="Public Domain",
        normalized_license="PUBLIC_DOMAIN",
        pipeline_status="HUMAN_VERIFIED",
    )
    bad_cand = VideoCandidate(
        platform="internet_archive",
        source_id="ia_export_fail",
        source_url="https://archive.org/details/thylacine_broken",
        stream_url="https://media.example.test/missing_404.mp4",
        title="Thylacine Broken Mirror",
        uploader_name="Prelinger Archives",
        uploader_trust_tier="INSTITUTIONAL",
        raw_license="CC BY 4.0",
        normalized_license="CC_BY",
        pipeline_status="HUMAN_VERIFIED",
    )

    p_good, _ = await upsert_candidate(db, good_cand, job_id=job.id)
    p_bad, _ = await upsert_candidate(db, bad_cand, job_id=job.id)

    with respx.mock(assert_all_mocked=False) as mock_router:
        mock_router.get("https://media.example.test/thylacine_1933.mp4").mock(
            return_value=httpx.Response(200, content=b"FAKE_MP4_BINARY_PAYLOAD")
        )
        mock_router.get("https://media.example.test/missing_404.mp4").mock(
            return_value=httpx.Response(404)
        )

        export_resp = await api_client.post(f"/api/v1/exports/{job.id}")
        assert export_resp.status_code == 201
        manifest = export_resp.json()

        assert manifest["total_verified"] == 2
        assert manifest["downloaded_count"] == 1
        assert manifest["failed_count"] == 1

        # Verify files on disk
        credits_path = Path(manifest["credits_file_path"])
        manifest_path = Path(manifest["export_dir"]) / "manifest.json"
        assert credits_path.is_file()
        assert manifest_path.is_file()

        credits_text = credits_path.read_text(encoding="utf-8")
        assert "Title: Thylacine 1933 Archival Film" in credits_text
        assert "Author / Creator: National Film and Sound Archive" in credits_text
        assert (
            "Source URL: https://commons.wikimedia.org/wiki/File:Thylacine_1933.webm"
            in credits_text
        )
        assert "License: Public Domain" in credits_text

        # Verify candidate status transitioned to EXPORTED
        good_doc = await db.video_candidates.find_one({"_id": p_good.id})
        bad_doc = await db.video_candidates.find_one({"_id": p_bad.id})
        assert good_doc is not None and good_doc["pipeline_status"] == "EXPORTED"
        assert bad_doc is not None and bad_doc["pipeline_status"] == "EXPORTED"

        # Re-export skips already-downloaded file cleanly
        re_export = await api_client.post(f"/api/v1/exports/{job.id}")
        assert re_export.status_code == 201
        by_id = {item["candidate_id"]: item for item in re_export.json()["items"]}
        assert by_id[p_good.id]["download_status"] == "skipped_existing"

        # GET /exports/{job_id} returns persisted manifest
        get_resp = await api_client.get(f"/api/v1/exports/{job.id}")
        assert get_resp.status_code == 200
        assert get_resp.json()["job_id"] == job.id
