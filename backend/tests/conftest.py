"""Shared pytest fixtures using an isolated real MongoDB database."""

from collections.abc import AsyncIterator
from pathlib import Path
from uuid import uuid4

import pytest
from asgi_lifespan import LifespanManager
from httpx import ASGITransport, AsyncClient

from app.core.config import Settings
from app.core.db import DatabaseManager
from app.main import create_app

TEST_WORKER_TOKEN = "test-worker-secret-token-12345"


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
