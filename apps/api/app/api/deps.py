"""Shared FastAPI dependencies for settings, authentication, and RBAC."""

from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.database import get_db_session
from app.core.exceptions import AuthenticationError, AuthorizationError
from app.core.security import TokenPayload, decode_access_token
from app.models.user import User
from app.services.auth_service import AuthService

_bearer_scheme = HTTPBearer(auto_error=False)


@dataclass(frozen=True, slots=True)
class AuthenticatedContext:
    """Authenticated user paired with validated token claims."""

    user: User
    token: TokenPayload


def get_app_settings(request: Request) -> Settings:
    """Return runtime Settings stored on FastAPI app state."""
    settings: Settings = request.app.state.settings
    return settings


async def get_auth_context(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
) -> AuthenticatedContext:
    """Validate bearer JWT and verify non-revoked session in PostgreSQL."""
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise AuthenticationError("Authentication credentials were not provided.")

    token_payload = decode_access_token(credentials.credentials, settings)
    try:
        user_id = UUID(token_payload.sub)
    except ValueError as exc:
        raise AuthenticationError("Malformed subject claim in token.") from exc

    auth_service = AuthService(session, settings)
    user = await auth_service.validate_active_user(user_id=user_id, jti=token_payload.jti)
    return AuthenticatedContext(user=user, token=token_payload)


async def get_current_user(
    auth_ctx: AuthenticatedContext = Depends(get_auth_context),
) -> User:
    """Convenience dependency returning only the authenticated User ORM entity."""
    return auth_ctx.user


def require_roles(
    *allowed_roles: str,
) -> Callable[[User], Coroutine[Any, Any, User]]:
    """Enforce role-based access control outside LLM/prompt logic."""

    async def _check_role(user: User = Depends(get_current_user)) -> User:
        if user.role not in allowed_roles:
            raise AuthorizationError("Insufficient permissions for this resource.")
        return user

    return _check_role
