"""Pytest fixtures providing an isolated PostgreSQL test database and HTTP client."""

from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.core.config import Settings
from app.main import create_app
from app.models import Base


def _test_settings(upload_dir: Path) -> Settings:
    base = Settings()
    test_db_name = f"{base.postgres_db}_test"
    return Settings(
        environment="test",
        postgres_user=base.postgres_user,
        postgres_password=base.postgres_password,
        postgres_db=test_db_name,
        postgres_host=base.postgres_host,
        postgres_port=base.postgres_port,
        DATABASE_URL=(
            f"postgresql+asyncpg://{base.postgres_user}:{base.postgres_password}"
            f"@{base.postgres_host}:{base.postgres_port}/{test_db_name}"
        ),
        jwt_secret_key="test-only-secret-key-at-least-32-characters-long",
        upload_dir=str(upload_dir),
        qdrant_enabled=False,
        ollama_enabled=False,
        qdrant_collection_name="personal_os_chunks_test",
        qdrant_memory_collection_name="personal_os_memories_test",
        log_level="WARNING",
    )


async def _ensure_test_database(settings: Settings) -> None:
    """Create the isolated *_test database if it does not already exist."""
    admin_url = (
        f"postgresql+asyncpg://{settings.postgres_user}:{settings.postgres_password}"
        f"@{settings.postgres_host}:{settings.postgres_port}/postgres"
    )
    engine = create_async_engine(admin_url, isolation_level="AUTOCOMMIT")
    try:
        async with engine.connect() as conn:
            result = await conn.execute(
                text("SELECT 1 FROM pg_database WHERE datname = :name"),
                {"name": settings.postgres_db},
            )
            if result.scalar_one_or_none() is None:
                await conn.execute(text(f'CREATE DATABASE "{settings.postgres_db}"'))
    finally:
        await engine.dispose()


@pytest.fixture
async def test_settings(tmp_path: Path) -> Settings:
    """Return isolated test Settings and ensure the test DB exists."""
    settings = _test_settings(tmp_path / "uploads")
    await _ensure_test_database(settings)
    return settings


_SCHEMA_RESET_DONE = False


@pytest.fixture
async def db_engine(test_settings: Settings) -> AsyncIterator[AsyncEngine]:
    """Ensure clean schema tables before each test and dispose engine afterward."""
    global _SCHEMA_RESET_DONE
    engine = create_async_engine(test_settings.database_url, pool_pre_ping=True)
    async with engine.begin() as conn:
        if not _SCHEMA_RESET_DONE:
            await conn.run_sync(Base.metadata.drop_all)
            _SCHEMA_RESET_DONE = True
        await conn.run_sync(Base.metadata.create_all)
        table_names = ", ".join(f'"{t.name}"' for t in reversed(Base.metadata.sorted_tables))
        if table_names:
            await conn.execute(text(f"TRUNCATE TABLE {table_names} RESTART IDENTITY CASCADE"))
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest.fixture
async def client(
    test_settings: Settings,
    db_engine: AsyncEngine,
) -> AsyncIterator[AsyncClient]:
    """Provide an ASGI AsyncClient with full FastAPI lifespan active."""
    _ = db_engine
    app = create_app(settings_override=test_settings)
    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as async_client:
            yield async_client
