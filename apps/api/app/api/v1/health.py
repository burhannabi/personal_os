"""Liveness and readiness health probes."""

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import check_database_health, get_db_session
from app.core.exceptions import ServiceUnavailableError

router = APIRouter(prefix="/health", tags=["health"])


class LiveResponse(BaseModel):
    """Liveness probe response."""

    status: str
    service: str


class ReadyResponse(BaseModel):
    """Readiness probe response."""

    status: str
    checks: dict[str, str]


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
