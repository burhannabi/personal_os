"""Integration tests for Projects CRUD, slug uniqueness, and user isolation."""

from httpx import AsyncClient


async def _auth_headers(client: AsyncClient, email: str) -> dict[str, str]:
    await client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "StrongPassword!123"},
    )
    login = await client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": "StrongPassword!123"},
    )
    token = login.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


async def test_project_crud_and_slug_uniqueness(client: AsyncClient) -> None:
    headers = await _auth_headers(client, "owner@example.com")

    create_resp = await client.post(
        "/api/v1/projects",
        headers=headers,
        json={"name": "Personal AI OS", "description": "Flagship system"},
    )
    assert create_resp.status_code == 201
    created = create_resp.json()
    assert created["slug"] == "personal-ai-os"
    assert created["status"] == "active"
    assert created["document_count"] == 0
    project_id = created["id"]

    # Duplicate derived slug for the same user returns 409
    dup_resp = await client.post(
        "/api/v1/projects",
        headers=headers,
        json={"name": "Personal AI OS"},
    )
    assert dup_resp.status_code == 409
    assert dup_resp.json()["error"]["code"] == "conflict"

    list_resp = await client.get("/api/v1/projects", headers=headers)
    assert list_resp.status_code == 200
    assert list_resp.json()["total"] == 1

    patch_resp = await client.patch(
        f"/api/v1/projects/{project_id}",
        headers=headers,
        json={"status": "archived", "description": "Archived description"},
    )
    assert patch_resp.status_code == 200
    assert patch_resp.json()["status"] == "archived"
    assert patch_resp.json()["description"] == "Archived description"

    del_resp = await client.delete(f"/api/v1/projects/{project_id}", headers=headers)
    assert del_resp.status_code == 204

    get_missing = await client.get(f"/api/v1/projects/{project_id}", headers=headers)
    assert get_missing.status_code == 404


async def test_projects_are_isolated_per_user(client: AsyncClient) -> None:
    user_a = await _auth_headers(client, "usera@example.com")
    user_b = await _auth_headers(client, "userb@example.com")

    resp_a = await client.post(
        "/api/v1/projects",
        headers=user_a,
        json={"name": "Alpha Project"},
    )
    project_id = resp_a.json()["id"]

    # User B can independently use the same slug and cannot read/modify/delete User A's project
    resp_b = await client.post(
        "/api/v1/projects",
        headers=user_b,
        json={"name": "Alpha Project"},
    )
    assert resp_b.status_code == 201

    assert (await client.get(f"/api/v1/projects/{project_id}", headers=user_b)).status_code == 404
    assert (
        await client.patch(
            f"/api/v1/projects/{project_id}",
            headers=user_b,
            json={"name": "Hijacked"},
        )
    ).status_code == 404
    assert (
        await client.delete(f"/api/v1/projects/{project_id}", headers=user_b)
    ).status_code == 404
