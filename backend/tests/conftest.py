"""Shared pytest fixtures using an isolated real MongoDB database."""

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path
from uuid import uuid4

import pytest
from asgi_lifespan import LifespanManager
from httpx import ASGITransport, AsyncClient

from app.core.config import Settings
from app.core.db import DatabaseManager
from app.main import create_app
from app.services.frame_extractor import resolve_binary

TEST_WORKER_TOKEN = "test-worker-secret-token-12345"


@pytest.fixture
async def synthetic_mp4(tmp_path: Path) -> Path:
    """Generate a real 6-second 1280x720 synthetic MP4 via ffmpeg."""
    ffmpeg_bin = resolve_binary("ffmpeg")
    assert ffmpeg_bin is not None, "ffmpeg must be installed to run synthetic MP4 tests"
    out_mp4 = tmp_path / "synthetic_test.mp4"
    proc = await asyncio.create_subprocess_exec(
        ffmpeg_bin,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "lavfi",
        "-i",
        "testsrc=duration=6:size=1280x720:rate=15",
        "-pix_fmt",
        "yuv420p",
        str(out_mp4),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    _, stderr = await proc.communicate()
    assert proc.returncode == 0, f"ffmpeg failed: {stderr.decode('utf-8', errors='ignore')}"
    assert out_mp4.is_file() and out_mp4.stat().st_size > 0
    return out_mp4


@pytest.fixture
def test_settings(tmp_path: Path) -> Settings:
    """Build isolated Settings targeting a unique temporary MongoDB database."""
    db_name = f"clipvault_test_{uuid4().hex[:12]}"
    return Settings(
        mongodb_uri="mongodb://localhost:27017",
        mongodb_db=db_name,
        storage_backend="local",
        local_data_dir=str(tmp_path / "data"),
        exports_dir=str(tmp_path / "exports"),
        vlm_provider="mock_test",
        embedding_provider="mock_test",
        faiss_index_dir=str(tmp_path / "indices"),
        worker_api_token=TEST_WORKER_TOKEN,
        worker_lease_seconds=300,
        enable_test_connector=True,
    )


@pytest.fixture
async def db_manager(test_settings: Settings) -> AsyncIterator[DatabaseManager]:
    """Connect to an isolated MongoDB database, ensure indexes, and drop on teardown."""
    manager = DatabaseManager(test_settings.mongodb_uri, test_settings.mongodb_db)
    await manager.connect()
    await manager.ensure_indexes()
    try:
        yield manager
    finally:
        await manager.db.client.drop_database(test_settings.mongodb_db)
        await manager.close()


@pytest.fixture
async def api_client(test_settings: Settings) -> AsyncIterator[AsyncClient]:
    """Provide an AsyncClient wired to the FastAPI app with full lifespan and clean DB teardown."""
    app = create_app(test_settings)
    async with LifespanManager(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            yield client
        await app.state.db.db.client.drop_database(test_settings.mongodb_db)
