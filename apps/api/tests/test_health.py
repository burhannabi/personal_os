"""Tests for health probes, middleware headers, and security configuration."""

import pytest
from httpx import AsyncClient
from pydantic import ValidationError
from sqlalchemy.exc import OperationalError

from app.api.v1 import health as health_module
from app.core.config import Settings


async def test_liveness_probe_and_security_headers(client: AsyncClient) -> None:
    response = await client.get("/health/live", headers={"X-Request-ID": "req-health-1"})
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "personal-ai-os-api"}
    assert response.headers["X-Request-ID"] == "req-health-1"
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Frame-Options"] == "DENY"


async def test_readiness_probe_ok(client: AsyncClient) -> None:
    response = await client.get("/api/v1/health/ready")
    assert response.status_code == 200
    assert response.json() == {"status": "ready", "checks": {"database": "ok"}}


async def test_readiness_probe_returns_503_on_db_error(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def failing_check(_session: object) -> bool:
        raise OperationalError("SELECT 1", {}, Exception("connection refused"))

    monkeypatch.setattr(health_module, "check_database_health", failing_check)
    response = await client.get("/api/v1/health/ready")
    assert response.status_code == 503
    body = response.json()
    assert body["error"]["code"] == "service_unavailable"
    assert body["error"]["details"] == {"database": "unreachable"}


def test_settings_rejects_short_or_default_prod_secret(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("JWT_SECRET_KEY", raising=False)
    monkeypatch.delenv("POSTGRES_PASSWORD", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)

    with pytest.raises(ValidationError):
        Settings(_env_file=None, environment="development", jwt_secret_key="too-short")

    with pytest.raises(ValidationError):
        Settings(_env_file=None, environment="production")

    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            environment="production",
            jwt_secret_key="prod-secret-key-at-least-32-characters-long",
        )

    prod_settings = Settings(
        _env_file=None,
        environment="production",
        jwt_secret_key="prod-secret-key-at-least-32-characters-long",
        postgres_password="strong-prod-db-password",
    )
    assert prod_settings.environment == "production"
