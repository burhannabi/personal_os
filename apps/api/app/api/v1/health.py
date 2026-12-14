"""Liveness, readiness, and local AI runtime health probes."""

import asyncio
from typing import cast

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.ollama_client import OllamaClient, build_ollama_client
from app.api.deps import get_app_settings
from app.core.config import Settings
from app.core.database import check_database_health, get_db_session
from app.core.exceptions import ServiceUnavailableError
from app.ingestion.vector_store import QdrantVectorStore, build_vector_store

router = APIRouter(prefix="/health", tags=["health"])


class LiveResponse(BaseModel):
    """Liveness probe response."""

    status: str
    service: str


class ReadyResponse(BaseModel):
    """Readiness probe response."""

    status: str
    checks: dict[str, str]


class QdrantStatusResponse(BaseModel):
    """Live Qdrant vector store health diagnostics."""

    enabled: bool
    reachable: bool
    collection_name: str
    collection_exists: bool
    points_count: int | None = None
    vector_size: int | None = None
    error: str | None = None


class OllamaStatusResponse(BaseModel):
    """Live local Ollama LLM/embedding runtime diagnostics."""

    enabled: bool
    reachable: bool
    embed_model: str
    chat_model: str
    embed_model_available: bool
    chat_model_available: bool
    models: list[str]
    error: str | None = None


class AiHealthResponse(BaseModel):
    """Combined status for vector retrieval (Qdrant) and local inference (Ollama)."""

    qdrant: QdrantStatusResponse
    ollama: OllamaStatusResponse


@router.get("/live", response_model=LiveResponse)
async def liveness() -> LiveResponse:
    """Confirm the API process is responsive without querying dependencies."""
    return LiveResponse(status="ok", service="personal-ai-os-api")


@router.get("/ready", response_model=ReadyResponse)
async def readiness(session: AsyncSession = Depends(get_db_session)) -> ReadyResponse:
    """Confirm PostgreSQL connectivity before accepting traffic."""
    try:
        healthy = await check_database_health(session)
    except SQLAlchemyError as exc:
        raise ServiceUnavailableError(
            "Database readiness check failed.",
            details={"database": "unreachable"},
        ) from exc

    if not healthy:
        raise ServiceUnavailableError(
            "Database readiness check failed.",
            details={"database": "unhealthy"},
        )

    return ReadyResponse(status="ready", checks={"database": "ok"})


@router.get("/ai", response_model=AiHealthResponse)
async def ai_health(
    request: Request,
    settings: Settings = Depends(get_app_settings),
) -> AiHealthResponse:
    """Inspect Qdrant vector store and local Ollama model availability."""
    ollama_client = cast(
        OllamaClient | None, getattr(request.app.state, "ollama_client", None)
    ) or build_ollama_client(settings)
    vector_store = cast(
        QdrantVectorStore | None, getattr(request.app.state, "vector_store", None)
    ) or build_vector_store(settings)
    qdrant_status, ollama_status = await asyncio.gather(
        vector_store.health(),
        ollama_client.health(),
    )
    return AiHealthResponse(
        qdrant=QdrantStatusResponse(
            enabled=qdrant_status.enabled,
            reachable=qdrant_status.reachable,
            collection_name=qdrant_status.collection_name,
            collection_exists=qdrant_status.collection_exists,
            points_count=qdrant_status.points_count,
            vector_size=qdrant_status.vector_size,
            error=qdrant_status.error,
        ),
        ollama=OllamaStatusResponse(
            enabled=ollama_status.enabled,
            reachable=ollama_status.reachable,
            embed_model=settings.ollama_embed_model,
            chat_model=settings.ollama_chat_model,
            embed_model_available=ollama_status.embed_model_available,
            chat_model_available=ollama_status.chat_model_available,
            models=ollama_status.models,
            error=ollama_status.error,
        ),
    )
