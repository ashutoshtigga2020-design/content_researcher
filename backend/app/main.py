"""FastAPI application entrypoint, CORS configuration, and MongoDB lifespan."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1 import candidates, exports, health, jobs, moments, reference, workers
from app.core.config import Settings, get_settings
from app.core.db import DatabaseManager
from app.core.storage import build_storage_backend


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure the ClipVault Local FastAPI application."""
    cfg = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        db_manager = DatabaseManager(cfg.mongodb_uri, cfg.mongodb_db)
        await db_manager.connect()
        await db_manager.ensure_indexes()
        app.state.settings = cfg
        app.state.db = db_manager
        app.state.storage = build_storage_backend(cfg)
        try:
            yield
        finally:
            await db_manager.close()

    app = FastAPI(
        title="ClipVault Local API",
        version="0.1.0",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_origins_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(health.router, prefix="/api/v1")
    app.include_router(jobs.router, prefix="/api/v1")
    app.include_router(candidates.router, prefix="/api/v1")
    app.include_router(reference.router, prefix="/api/v1")
    app.include_router(exports.router, prefix="/api/v1")
    app.include_router(moments.router, prefix="/api/v1")
    app.include_router(workers.router, prefix="/api/v1")
    return app


app = create_app()
