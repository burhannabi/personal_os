"""Repository for User and UserSession persistence."""

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.user import User, UserSession


class UserRepository:
    """Data-access operations for users and active JWT sessions."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def count_users(self) -> int:
        """Return total number of registered user accounts."""
        stmt = select(func.count()).select_from(User)
        result = await self._session.execute(stmt)
        return int(result.scalar_one())

    async def get_by_id(self, user_id: UUID) -> User | None:
        """Fetch a user by primary key."""
        stmt = select(User).where(User.id == user_id)
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_email(self, email: str) -> User | None:
        """Fetch a user by normalized email address."""
        stmt = select(User).where(User.email == email.strip().lower())
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def create_user(
        self,
        *,
        email: str,
        password_hash: str,
        full_name: str | None,
        role: str,
    ) -> User:
        """Insert a new user record and flush to assign its UUID."""
        user = User(
            email=email.strip().lower(),
            password_hash=password_hash,
            full_name=full_name,
            role=role,
            is_active=True,
        )
        self._session.add(user)
        await self._session.flush()
        await self._session.refresh(user)
        return user

    async def create_session(
        self,
        *,
        user_id: UUID,
        jti: str,
        expires_at: datetime,
    ) -> UserSession:
        """Persist a newly issued token session for revocation tracking."""
        user_session = UserSession(
            user_id=user_id,
            jti=jti,
            expires_at=expires_at,
        )
        self._session.add(user_session)
        await self._session.flush()
        return user_session

    async def get_active_session(self, *, jti: str, user_id: UUID) -> UserSession | None:
        """Return a non-revoked, unexpired session matching jti and user_id."""
        now = datetime.now(UTC)
        stmt = select(UserSession).where(
            UserSession.jti == jti,
            UserSession.user_id == user_id,
            UserSession.revoked_at.is_(None),
            UserSession.expires_at > now,
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def revoke_session(self, *, jti: str, user_id: UUID) -> bool:
        """Revoke an active session matching jti and user_id."""
        user_session = await self.get_active_session(jti=jti, user_id=user_id)
        if user_session is None:
            return False
        user_session.revoked_at = datetime.now(UTC)
        await self._session.flush()
        return True
