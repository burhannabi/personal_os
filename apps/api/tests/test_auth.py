"""Tests for user registration, authentication, session revocation, and RBAC."""

import pytest
from httpx import AsyncClient

from app.api.deps import require_roles
from app.core.exceptions import AuthorizationError
from app.models.user import User


async def test_require_roles_blocks_unauthorized_member() -> None:
    checker = require_roles("admin")
    admin_user = User(email="a@example.com", password_hash="x", role="admin", is_active=True)
    member_user = User(email="m@example.com", password_hash="x", role="member", is_active=True)

    assert await checker(admin_user) is admin_user

    with pytest.raises(AuthorizationError):
        await checker(member_user)


async def test_registration_bootstraps_first_user_as_admin(client: AsyncClient) -> None:
    first_resp = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "  Admin@Example.com ",
            "password": "StrongPassword!123",
            "full_name": "First Admin",
        },
    )
    assert first_resp.status_code == 201
    first_data = first_resp.json()
    assert first_data["email"] == "admin@example.com"
    assert first_data["role"] == "admin"
    assert "password_hash" not in first_data

    second_resp = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "member@example.com",
            "password": "AnotherPassword!123",
            "full_name": "Standard Member",
        },
    )
    assert second_resp.status_code == 201
    assert second_resp.json()["role"] == "member"


async def test_duplicate_registration_returns_409(client: AsyncClient) -> None:
    payload = {"email": "dup@example.com", "password": "StrongPassword!123"}
    assert (await client.post("/api/v1/auth/register", json=payload)).status_code == 201

    dup_resp = await client.post("/api/v1/auth/register", json=payload)
    assert dup_resp.status_code == 409
    assert dup_resp.json()["error"]["code"] == "conflict"


async def test_login_me_and_logout_revocation_flow(client: AsyncClient) -> None:
    await client.post(
        "/api/v1/auth/register",
        json={"email": "alice@example.com", "password": "StrongPassword!123"},
    )

    login_resp = await client.post(
        "/api/v1/auth/login",
        json={"email": "ALICE@example.com", "password": "StrongPassword!123"},
    )
    assert login_resp.status_code == 200
    token_data = login_resp.json()
    token = token_data["access_token"]
    assert token_data["token_type"] == "bearer"
    assert token_data["user"]["email"] == "alice@example.com"

    auth_headers = {"Authorization": f"Bearer {token}"}
    me_resp = await client.get("/api/v1/auth/me", headers=auth_headers)
    assert me_resp.status_code == 200
    assert me_resp.json()["email"] == "alice@example.com"

    logout_resp = await client.post("/api/v1/auth/logout", headers=auth_headers)
    assert logout_resp.status_code == 204

    me_after_logout = await client.get("/api/v1/auth/me", headers=auth_headers)
    assert me_after_logout.status_code == 401
    assert me_after_logout.json()["error"]["code"] == "authentication_failed"


async def test_invalid_credentials_and_missing_token_return_401(client: AsyncClient) -> None:
    await client.post(
        "/api/v1/auth/register",
        json={"email": "bob@example.com", "password": "StrongPassword!123"},
    )

    bad_pw = await client.post(
        "/api/v1/auth/login",
        json={"email": "bob@example.com", "password": "WrongPassword!"},
    )
    assert bad_pw.status_code == 401
    assert bad_pw.json()["error"]["code"] == "authentication_failed"

    unauth_me = await client.get("/api/v1/auth/me")
    assert unauth_me.status_code == 401

    bad_token_me = await client.get(
        "/api/v1/auth/me",
        headers={"Authorization": "Bearer not-a-real-jwt"},
    )
    assert bad_token_me.status_code == 401


async def test_validation_and_http_errors_use_unified_envelope(client: AsyncClient) -> None:
    short_pw = await client.post(
        "/api/v1/auth/register",
        json={"email": "bad@example.com", "password": "short"},
    )
    assert short_pw.status_code == 422
    body = short_pw.json()
    assert body["error"]["code"] == "validation_error"
    assert body["error"]["request_id"]
    assert len(body["error"]["details"]["issues"]) >= 1

    not_found = await client.get("/api/v1/nonexistent-route")
    assert not_found.status_code == 404
    assert not_found.json()["error"]["code"] == "http_error"
