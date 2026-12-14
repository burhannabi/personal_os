"""Authentication business logic: registration, login, session tracking, logout."""

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.exceptions import AuthenticationError, ConflictError
from app.core.security import create_access_token, hash_password, verify_password
from app.models.user import User
from app.repositories.user_repository import UserRepository
from app.schemas.auth import LoginRequest, RegisterRequest, TokenResponse, UserResponse
from app.services.audit_service import AuditService


class AuthService:
    """Service handling account lifecycle and bearer session issuance."""

    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self._session = session
        self._settings = settings
        self._users = UserRepository(session)
        self._audit = AuditService(session)

    async def register_user(self, payload: RegisterRequest) -> UserResponse:
        """Register a new user; the very first user bootstraps as admin."""
        existing = await self._users.get_by_email(payload.email)
        if existing is not None:
            raise ConflictError("An account with this email address already exists.")

        user_count = await self._users.count_users()
        assigned_role = "admin" if user_count == 0 else "member"

        user = await self._users.create_user(
            email=payload.email,
            password_hash=hash_password(payload.password),
            full_name=payload.full_name,
            role=assigned_role,
        )
        await self._audit.record_event(
            user_id=user.id,
            action="auth.register",
            resource_type="user",
            resource_id=str(user.id),
            details={"role": assigned_role},
        )
        await self._session.commit()
        return UserResponse.model_validate(user)

    async def login(self, payload: LoginRequest) -> TokenResponse:
        """Verify credentials, persist a session record, and mint a JWT."""
        user = await self._users.get_by_email(payload.email)
        if user is None or not verify_password(payload.password, user.password_hash):
            await self._audit.record_event(
                user_id=user.id if user is not None else None,
                action="auth.login",
                resource_type="session",
                outcome="failure",
                details={"email": payload.email},
            )
            await self._session.commit()
            raise AuthenticationError("Invalid email or password.")

        if not user.is_active:
            await self._audit.record_event(
                user_id=user.id,
                action="auth.login",
                resource_type="session",
                outcome="failure",
                details={"reason": "inactive_user"},
            )
            await self._session.commit()
            raise AuthenticationError("Account is inactive.")

        token, jti, expires_at = create_access_token(
            user_id=user.id,
            role=user.role,
            settings=self._settings,
        )
        await self._users.create_session(user_id=user.id, jti=jti, expires_at=expires_at)
        await self._audit.record_event(
            user_id=user.id,
            action="auth.login",
            resource_type="session",
            resource_id=jti,
            outcome="success",
        )
        await self._session.commit()

        return TokenResponse(
            access_token=token,
            expires_in=self._settings.access_token_expire_minutes * 60,
            user=UserResponse.model_validate(user),
        )

    async def logout(self, *, user: User, jti: str) -> None:
        """Revoke the active token session and record the logout event."""
        revoked = await self._users.revoke_session(jti=jti, user_id=user.id)
        await self._audit.record_event(
            user_id=user.id,
            action="auth.logout",
            resource_type="session",
            resource_id=jti,
            outcome="success" if revoked else "noop",
        )
        await self._session.commit()

    async def validate_active_user(self, *, user_id: UUID, jti: str) -> User:
        """Resolve an active user whose session JTI has not been revoked."""
        active_session = await self._users.get_active_session(jti=jti, user_id=user_id)
        if active_session is None:
            raise AuthenticationError("Session has expired or been revoked.")

        user = await self._users.get_by_id(user_id)
        if user is None or not user.is_active:
            raise AuthenticationError("User account is unavailable.")
        return user
