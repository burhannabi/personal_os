"""Typed application configuration loaded from environment variables."""

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_DEFAULT_DEV_SECRET = "dev-only-insecure-secret-key-change-me-32chars"  # noqa: S105
_DEFAULT_DEV_DB_PASSWORD = "personal_os_dev_password"  # noqa: S105


class Settings(BaseSettings):
    """Application runtime settings."""

    model_config = SettingsConfigDict(
        env_file=(".env", "../../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "Personal AI OS API"
    app_version: str = "0.1.0"
    environment: Literal["development", "test", "staging", "production"] = "development"
    log_level: str = "INFO"

    postgres_user: str = "personal_os"
    postgres_password: str = _DEFAULT_DEV_DB_PASSWORD
    postgres_db: str = "personal_os"
    postgres_host: str = "127.0.0.1"
    postgres_port: int = 5432
    database_url_override: str | None = Field(default=None, alias="DATABASE_URL")

    jwt_secret_key: SecretStr = SecretStr(_DEFAULT_DEV_SECRET)
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 60

    upload_dir: str = "./data/uploads"
    max_upload_bytes: int = 52_428_800
    cors_origins: list[str] = Field(
        default_factory=lambda: ["http://localhost:3000", "http://127.0.0.1:3000"]
    )

    qdrant_enabled: bool = True
    qdrant_url: str = "http://127.0.0.1:6333"
    qdrant_api_key: SecretStr | None = None
    qdrant_collection_name: str = "personal_os_chunks"
    qdrant_memory_collection_name: str = "personal_os_memories"
    qdrant_timeout_seconds: float = 5.0

    ollama_enabled: bool = True
    ollama_base_url: str = "http://127.0.0.1:11434"
    ollama_embed_model: str = "nomic-embed-text"
    ollama_chat_model: str = "llama3.2"
    ollama_classification_model: str | None = None
    ollama_reasoning_model: str | None = None
    ollama_verification_model: str | None = None
    ollama_timeout_seconds: float = 30.0

    retrieval_rrf_k: int = 60
    retrieval_dense_limit: int = 20
    retrieval_lexical_limit: int = 20
    retrieval_rerank_mode: Literal["heuristic", "ollama", "off"] = "heuristic"
    retrieval_max_retries: int = 1
    verification_llm_enabled: bool = False
    orchestrator_llm_routing_enabled: bool = False
    memory_auto_approve_threshold: float = 0.85
    memory_llm_extraction_enabled: bool = False

    @property
    def database_url(self) -> str:
        """Return explicit DATABASE_URL or construct an asyncpg DSN."""
        if self.database_url_override:
            return self.database_url_override
        return (
            f"postgresql+asyncpg://{self.postgres_user}:{self.postgres_password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )

    @model_validator(mode="after")
    def validate_security_settings(self) -> "Settings":
        """Reject weak or default secrets outside development/test."""
        secret = self.jwt_secret_key.get_secret_value()
        if len(secret) < 32:
            raise ValueError("JWT_SECRET_KEY must be at least 32 characters long")
        if self.environment in {"staging", "production"}:
            if secret == _DEFAULT_DEV_SECRET:
                raise ValueError("JWT_SECRET_KEY must be overridden in staging/production")
            if self.postgres_password == _DEFAULT_DEV_DB_PASSWORD or (
                self.database_url_override is not None
                and _DEFAULT_DEV_DB_PASSWORD in self.database_url_override
            ):
                raise ValueError("POSTGRES_PASSWORD must be overridden in staging/production")
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached Settings instance."""
    return Settings()
