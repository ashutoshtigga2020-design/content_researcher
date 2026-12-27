"""Real ffmpeg + FAISS + MongoDB + Colab worker integration tests for Phase 8 Moment Finder."""

import asyncio
import json
import sys
from pathlib import Path

import httpx
from asgi_lifespan import LifespanManager
from httpx import ASGITransport, AsyncClient

from app.core.config import REPO_ROOT, Settings
from app.main import create_app
from app.services.frame_extractor import resolve_binary
from app.services.video_indexer import probe_video_metadata
from tests.conftest import TEST_WORKER_TOKEN

if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from colab_worker.worker_core import (  # noqa: E402
    WorkerConfig,
    run_http_grounding_until_drained,
)


async def _generate_three_color_mp4(out_path: Path) -> Path:
    """Generate a real 15-second MP4: 0-5s blue, 5-10s red, 10-15s green (with silent audio)."""
    ffmpeg_bin = resolve_binary("ffmpeg")
    assert ffmpeg_bin is not None, "ffmpeg must be installed"

    filter_complex = (
        "color=c=blue:s=640x360:d=5:r=15[v0];"
        "color=c=red:s=640x360:d=5:r=15[v1];"
        "color=c=green:s=640x360:d=5:r=15[v2];"
        "[v0][v1][v2]concat=n=3:v=1:a=0[v];"
        "anullsrc=r=44100:cl=stereo:d=15[a]"
    )
    proc = await asyncio.create_subprocess_exec(
        ffmpeg_bin,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-filter_complex",
        filter_complex,
        "-map",
        "[v]",
        "-map",
        "[a]",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-shortest",
        str(out_path),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    _, stderr = await proc.communicate()
    assert proc.returncode == 0, f"ffmpeg synthetic 15s MP4 failed: {stderr.decode()}"
    assert out_path.is_file() and out_path.stat().st_size > 0
    return out_path


async def test_moment_pipeline_real_ffmpeg_faiss_colab_worker_and_clip_cutter(
    test_settings: Settings,
    tmp_path: Path,
) -> None:
    """End-to-end: 15s multi-segment MP4 -> FAISS index -> Colab worker grounding -> ffmpeg cut."""
    mp4_path = await _generate_three_color_mp4(tmp_path / "three_segments_15s.mp4")

    colab_settings = test_settings.model_copy(
        update={
            "vlm_provider": "colab_worker",
            "embedding_provider": "mock_test",
            "faiss_index_dir": str(tmp_path / "indices"),
        }
    )
    app = create_app(colab_settings)

    async with LifespanManager(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            # 1. Upload & index 15-second synthetic MP4
            upload_resp = await client.post(
                "/api/v1/moments/videos/index",
                files={"file": ("three_segments_15s.mp4", mp4_path.read_bytes(), "video/mp4")},
                data={"title": "Three Color Test Video"},
            )
            assert upload_resp.status_code == 201
            video_id = upload_resp.json()["_id"]

            vid_resp = await client.get(f"/api/v1/moments/videos/{video_id}")
            assert vid_resp.status_code == 200
            video = vid_resp.json()
            assert video["index_status"] == "READY"
            assert 13 <= video["frame_count"] <= 17
            assert video["faiss_index_path"]
            assert Path(video["faiss_index_path"]).is_file()

            # Verify HTTP streaming endpoint works
            stream_resp = await client.get(f"/api/v1/moments/videos/{video_id}/stream")
            assert stream_resp.status_code == 200
            assert "video/mp4" in stream_resp.headers.get("content-type", "")

            # 2. Run search targeting middle red segment (5-10s) -> queues READY_FOR_GROUNDING
            search_resp = await client.post(
                f"/api/v1/moments/videos/{video_id}/search",
                json={"query_text": "red scene", "boolean_mode": "AUTO"},
            )
            assert search_resp.status_code == 201
            q_before = search_resp.json()
            query_id = q_before["_id"]
            assert q_before["pipeline_status"] == "READY_FOR_GROUNDING"
            assert len(q_before["coarse_windows"]) >= 1
            assert len(q_before["coarse_windows"][0]["dense_frame_keys"]) >= 5

            # 3. Execute Colab pull-worker dry-run for TEMPORAL_GROUNDING with malformed-JSON retry
            calls = {"n": 0}

            def mock_ollama(request: httpx.Request) -> httpx.Response:
                calls["n"] += 1
                if calls["n"] == 1:
                    return httpx.Response(200, json={"message": {"content": "NOT JSON {"}})
                return httpx.Response(
                    200,
                    json={
                        "message": {
                            "content": json.dumps(
                                {
                                    "query": "red scene",
                                    "window_start_sec": 0.0,
                                    "window_end_sec": 15.0,
                                    "moments": [
                                        {
                                            "start_sec": 5.0,
                                            "end_sec": 10.0,
                                            "confidence": 0.96,
                                            "action_verified": True,
                                            "description": "Solid red segment from 5s to 10s",
                                        }
                                    ],
                                }
                            )
                        }
                    },
                )

            ollama_client = httpx.AsyncClient(transport=httpx.MockTransport(mock_ollama))
            try:
                cfg = WorkerConfig(
                    mode="http_api",
                    worker_id="colab-grounding-dryrun",
                    batch_size=3,
                    api_base_url="http://testserver",
                    worker_api_token=TEST_WORKER_TOKEN,
                    ollama_base_url="http://mock-ollama:11434",
                )
                processed = await run_http_grounding_until_drained(
                    cfg,
                    api_client=client,
                    ollama_client=ollama_client,
                )
            finally:
                await ollama_client.aclose()

            assert processed == 1
            assert calls["n"] == 2  # 1 malformed JSON + 1 automatic retry

            q_after = (await client.get(f"/api/v1/moments/queries/{query_id}")).json()
            assert q_after["pipeline_status"] == "COMPLETED"
            assert len(q_after["matched_moments"]) == 1
            m0 = q_after["matched_moments"][0]
            assert 4.5 <= m0["start_sec"] <= 5.5
            assert 9.5 <= m0["end_sec"] <= 10.5

            # 4. Cut & export sub-clip via ffmpeg and verify duration with ffprobe within +-0.5s
            cut_resp = await client.post(
                f"/api/v1/moments/queries/{query_id}/cut",
                json={
                    "clips": [
                        {
                            "start_sec": m0["start_sec"],
                            "end_sec": m0["end_sec"],
                            "label": "red_middle",
                            "pad_sec": 0.5,
                        }
                    ]
                },
            )
            assert cut_resp.status_code == 201
            cut_body = cut_resp.json()
            assert Path(cut_body["manifest_path"]).is_file()
            exported_file = Path(cut_body["exported_clips"][0]["file_path"])
            assert exported_file.is_file() and exported_file.stat().st_size > 1000

            probed_dur, probed_w, probed_h = await probe_video_metadata(str(exported_file))
            expected_dur = (m0["end_sec"] + 0.5) - (m0["start_sec"] - 0.5)
            assert abs(probed_dur - expected_dur) <= 0.5
            assert probed_w == 640 and probed_h == 360

        await app.state.db.db.client.drop_database(colab_settings.mongodb_db)


async def test_inline_mock_moment_search_localizes_middle_red_segment(
    api_client: AsyncClient,
    tmp_path: Path,
) -> None:
    """Inline mock_test VLM grounding localizes the 5-10s red segment accurately."""
    mp4_path = await _generate_three_color_mp4(tmp_path / "inline_15s.mp4")

    upload_resp = await api_client.post(
        "/api/v1/moments/videos/index",
        files={"file": ("inline_15s.mp4", mp4_path.read_bytes(), "video/mp4")},
        data={"title": "Inline Three Segment Video"},
    )
    assert upload_resp.status_code == 201
    video_id = upload_resp.json()["_id"]

    search_resp = await api_client.post(
        f"/api/v1/moments/videos/{video_id}/search",
        json={"query_text": "red scene", "boolean_mode": "AUTO"},
    )
    assert search_resp.status_code == 201
    q = search_resp.json()
    assert q["pipeline_status"] == "COMPLETED"
    assert len(q["matched_moments"]) >= 1
    m0 = q["matched_moments"][0]
    assert 4.0 <= m0["start_sec"] <= 6.0
    assert 9.0 <= m0["end_sec"] <= 11.5


def test_colab_notebook_valid_json_after_phase_8_upgrade() -> None:
    """Validate colab_worker/vlm_worker.ipynb parses cleanly as nbformat v4 JSON."""
    nb_path = REPO_ROOT / "colab_worker" / "vlm_worker.ipynb"
    nb = json.loads(nb_path.read_text(encoding="utf-8"))
    assert nb["nbformat"] == 4
    assert isinstance(nb["cells"], list) and len(nb["cells"]) >= 4
