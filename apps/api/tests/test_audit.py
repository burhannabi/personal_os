"""Tests for audit log redaction and role-based audit trail scoping."""

from httpx import AsyncClient

from app.services.audit_service import _sanitize_details


def test_audit_details_redacts_sensitive_keys() -> None:
    raw = {
        "email": "user@example.com",
        "password": "plain-secret-value",
        "nested": {
            "api_key": "sk-12345",
            "access_token": "jwt-value",
            "safe": "kept",
        },
    }
    cleaned = _sanitize_details(raw)
    assert cleaned == {
        "email": "user@example.com",
        "password": "[REDACTED]",
        "nested": {
            "api_key": "[REDACTED]",
            "access_token": "[REDACTED]",
            "safe": "kept",
        },
    }


async def test_audit_endpoint_rbac_scoping(client: AsyncClient) -> None:
    admin_reg = await client.post(
        "/api/v1/auth/register",
        json={"email": "admin@example.com", "password": "AdminPassword!123"},
    )
    admin_id = admin_reg.json()["id"]

    member_reg = await client.post(
        "/api/v1/auth/register",
        json={"email": "member@example.com", "password": "MemberPassword!123"},
    )
    member_id = member_reg.json()["id"]

    admin_login = await client.post(
        "/api/v1/auth/login",
        json={"email": "admin@example.com", "password": "AdminPassword!123"},
    )
    admin_headers = {"Authorization": f"Bearer {admin_login.json()['access_token']}"}

    member_login = await client.post(
        "/api/v1/auth/login",
        json={"email": "member@example.com", "password": "MemberPassword!123"},
    )
    member_headers = {"Authorization": f"Bearer {member_login.json()['access_token']}"}

    # Member sees only own audit entries
    member_logs_resp = await client.get("/api/v1/audit", headers=member_headers)
    assert member_logs_resp.status_code == 200
    member_logs = member_logs_resp.json()
    assert member_logs["total"] >= 2
    assert all(item["user_id"] == member_id for item in member_logs["items"])

    # Member cannot inspect another user's audit trail
    forbidden_resp = await client.get(
        f"/api/v1/audit?user_id={admin_id}",
        headers=member_headers,
    )
    assert forbidden_resp.status_code == 403
    assert forbidden_resp.json()["error"]["code"] == "forbidden"

    # Admin can inspect across all users and filter by action
    admin_logs_resp = await client.get(
        "/api/v1/audit?action=auth.login",
        headers=admin_headers,
    )
    assert admin_logs_resp.status_code == 200
    admin_logs = admin_logs_resp.json()
    user_ids = {item["user_id"] for item in admin_logs["items"]}
    assert admin_id in user_ids
    assert member_id in user_ids
