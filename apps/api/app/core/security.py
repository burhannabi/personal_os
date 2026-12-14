"""Password hashing (Argon2id) and JWT token utilities."""

from datetime import UTC, datetime, timedelta
from typing import Literal
from uuid import UUID, uuid4

import jwt
from pwdlib import PasswordHash
from pydantic import BaseModel

from app.core.config import Settings
from app.core.exceptions import AuthenticationError

_password_hasher = PasswordHash.recommended()


class TokenPayload(BaseModel):
    """Validated claims extracted from a bearer JWT."""

    sub: str
    role: str
    jti: str
    exp: int
    iat: int
    type: Literal["access"]


def hash_password(plain_password: str) -> str:
    """Hash a plaintext password using Argon2id."""
    return _password_hasher.hash(plain_password)


def verify_password(plain_password: str, password_hash: str) -> bool:
    """Verify a plaintext password against a stored Argon2id hash."""
    return _password_hasher.verify(plain_password, password_hash)


def create_access_token(
    *,
    user_id: UUID,
    role: str,
    settings: Settings,
    jti: str | None = None,
) -> tuple[str, str, datetime]:
    """Mint a signed JWT access token and return (token, jti, expires_at)."""
    now = datetime.now(UTC)
    expires_at = now + timedelta(minutes=settings.access_token_expire_minutes)
    token_jti = jti or str(uuid4())

    payload = {
        "sub": str(user_id),
        "role": role,
        "jti": token_jti,
        "iat": int(now.timestamp()),
        "exp": int(expires_at.timestamp()),
        "type": "access",
    }
    encoded = jwt.encode(
        payload,
        settings.jwt_secret_key.get_secret_value(),
        algorithm=settings.jwt_algorithm,
    )
    return encoded, token_jti, expires_at


def decode_access_token(token: str, settings: Settings) -> TokenPayload:
    """Decode and validate an access JWT, raising AuthenticationError on failure."""
    try:
        raw = jwt.decode(
            token,
            settings.jwt_secret_key.get_secret_value(),
            algorithms=[settings.jwt_algorithm],
            options={"require": ["sub", "role", "jti", "exp", "iat", "type"]},
        )
        payload = TokenPayload.model_validate(raw)
    except (jwt.PyJWTError, ValueError) as exc:
        raise AuthenticationError("Invalid or expired authentication token.") from exc
    return payload
