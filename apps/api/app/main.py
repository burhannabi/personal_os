"""FastAPI application entrypoint and lifespan management."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.ai.ollama_client import build_ollama_client
from app.api.v1.actions import router as actions_router
from app.api.v1.audit import router as audit_router
from app.api.v1.auth import router as auth_router
from app.api.v1.chat import router as chat_router
from app.api.v1.conversations import router as conversations_router
from app.api.v1.documents import router as documents_router
from app.api.v1.health import router as health_router
from app.api.v1.memories import router as memories_router
from app.api.v1.projects import router as projects_router
from app.api.v1.search import router as search_router
from app.api.v1.tasks import router as tasks_router
from app.core.config import Settings, get_settings
from app.core.database import build_engine, build_session_factory
from app.core.exceptions import register_exception_handlers
from app.core.logging import configure_logging
from app.core.middleware import RequestContextMiddleware
from app.ingestion.vector_store import build_memory_vector_store, build_vector_store
from app.services.run_stream_broker import RunStreamBroker


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Initialize and cleanly dispose shared async resources."""
    settings: Settings = app.state.settings
    engine = build_engine(settings)
    broker = RunStreamBroker()
    app.state.db_engine = engine
    app.state.session_factory = build_session_factory(engine)
    app.state.run_broker = broker
    app.state.ollama_client = build_ollama_client(settings)
    app.state.vector_store = build_vector_store(settings)
    app.state.memory_store = build_memory_vector_store(settings)
    try:
        yield
    finally:
        await broker.shutdown()
        await engine.dispose()


def create_app(settings_override: Settings | None = None) -> FastAPI:
    """Construct and configure the FastAPI application instance."""
    settings = settings_override or get_settings()
    configure_logging(
        log_level=settings.log_level,
        json_logs=settings.environment in {"staging", "production"},
    )

    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        lifespan=lifespan,
    )
    app.state.settings = settings

    app.add_middleware(RequestContextMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-Request-ID", "Last-Event-ID"],
    )

    register_exception_handlers(app)

    # Root probes for container orchestrators plus versioned API routes
    app.include_router(health_router)
    app.include_router(health_router, prefix="/api/v1")
    app.include_router(auth_router, prefix="/api/v1")
    app.include_router(audit_router, prefix="/api/v1")
    app.include_router(projects_router, prefix="/api/v1")
    app.include_router(documents_router, prefix="/api/v1")
    app.include_router(chat_router, prefix="/api/v1")
    app.include_router(conversations_router, prefix="/api/v1")
    app.include_router(search_router, prefix="/api/v1")
    app.include_router(memories_router, prefix="/api/v1")
    app.include_router(actions_router, prefix="/api/v1")
    app.include_router(tasks_router, prefix="/api/v1")

    return app


app = create_app()
