"""Pydantic v2 application settings loaded from environment variables."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_ENV_FILE = REPO_ROOT / ".env"

StorageBackendType = Literal["local", "r2"]
VLMProviderType = Literal["colab_worker", "ollama_local", "openai_compatible", "mock_test"]
EmbeddingProviderType = Literal["siglip2", "mock_test"]


class Settings(BaseSettings):
    """Application settings loaded from `.env` and process environment."""

    model_config = SettingsConfigDict(
        env_file=str(DEFAULT_ENV_FILE),
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # Database
    mongodb_uri: str = Field(default="mongodb://localhost:27017")
    mongodb_db: str = Field(default="clipvault_local")

    # Storage
    storage_backend: StorageBackendType = Field(default="local")
    local_data_dir: str = Field(default="./backend/data")
    exports_dir: str = Field(default="./exports")

    # Cloudflare R2 (optional unless storage_backend == "r2")
    r2_account_id: str = Field(default="")
    r2_access_key_id: str = Field(default="")
    r2_secret_access_key: str = Field(default="")
    r2_bucket_name: str = Field(default="clipvault-keyframes")
    r2_public_base_url: str = Field(default="")

    # VLM
    vlm_provider: VLMProviderType = Field(default="colab_worker")
    vlm_model_name: str = Field(default="qwen3.5:9b")
    ollama_base_url: str = Field(default="http://localhost:11434")

    # OpenAI-compatible vision endpoint
    openai_compat_base_url: str = Field(default="")
    openai_compat_api_key: str = Field(default="")
    openai_compat_model: str = Field(default="")

    # Worker auth & lease
    worker_api_token: str = Field(default="")
    worker_lease_seconds: int = Field(default=300, ge=10, le=3600)

    # Video platform API keys
    youtube_api_key: str = Field(default="")
    pexels_api_key: str = Field(default="")
    pixabay_api_key: str = Field(default="")

    # Frame extraction
    enable_ytdlp_frames: bool = Field(default=False)
    keyframe_count: int = Field(default=4, ge=1, le=8)
    keyframe_max_width: int = Field(default=768, ge=128, le=1920)
    wikimedia_user_agent: str = Field(
        default=(
            "ClipVaultLocal/1.0 "
            "(https://github.com/ashutoshtigga2020-design/content_researcher)"
        )
    )

    # Server & testing
    backend_cors_origins: str = Field(
        default="http://localhost:5173,http://127.0.0.1:5173"
    )
    enable_test_connector: bool = Field(default=False)

    # Temporal Video Grounding & Moment Finder (Phase 8)
    embedding_provider: EmbeddingProviderType = Field(default="siglip2")
    siglip_model_name: str = Field(default="google/siglip2-so400m-patch14-384")
    enable_whisper_transcript: bool = Field(default=False)
    moment_index_fps: float = Field(default=1.0, gt=0.0, le=10.0)
    moment_dense_fps: float = Field(default=2.0, gt=0.0, le=10.0)
    short_video_fastpath_sec: float = Field(default=180.0, gt=0.0)
    faiss_index_dir: str = Field(default="./backend/data/indices")

    @property
    def cors_origins_list(self) -> list[str]:
        """Return parsed list of allowed CORS origins."""
        return [
            origin.strip()
            for origin in self.backend_cors_origins.split(",")
            if origin.strip()
        ]

    def resolved_local_data_dir(self) -> Path:
        """Resolve local data directory relative to repo root if not absolute."""
        path = Path(self.local_data_dir)
        return path if path.is_absolute() else (REPO_ROOT / path).resolve()

    def resolved_exports_dir(self) -> Path:
        """Resolve exports directory relative to repo root if not absolute."""
        path = Path(self.exports_dir)
        return path if path.is_absolute() else (REPO_ROOT / path).resolve()

    def resolved_faiss_index_dir(self) -> Path:
        """Resolve FAISS index directory relative to repo root if not absolute."""
        path = Path(self.faiss_index_dir)
        return path if path.is_absolute() else (REPO_ROOT / path).resolve()


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached Settings instance."""
    return Settings()
