"""Integration tests for Documents upload, hashing, versioning, preview, outbox, and delete."""

import asyncio
import hashlib
from pathlib import Path

from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.core.config import Settings
from app.main import create_app
from app.models.outbox import OutboxEvent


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


async def test_document_upload_versioning_preview_outbox_and_delete(
    client: AsyncClient,
    db_engine: AsyncEngine,
    test_settings: Settings,
) -> None:
    headers = await _auth_headers(client, "docowner@example.com")

    proj_resp = await client.post(
        "/api/v1/projects",
        headers=headers,
        json={"name": "ATG Knowledge"},
    )
    project_id = proj_resp.json()["id"]

    v1_bytes = b"# ATG Architecture\nUses PostgreSQL and Qdrant.\n"
    expected_v1_hash = hashlib.sha256(v1_bytes).hexdigest()

    upload_resp = await client.post(
        "/api/v1/documents/upload",
        headers=headers,
        data={"project_id": project_id, "is_confidential": "true"},
        files={"file": ("atg_architecture.md", v1_bytes, "text/markdown")},
    )
    assert upload_resp.status_code == 201
    doc = upload_resp.json()
    doc_id = doc["id"]
    assert doc["title"] == "atg_architecture.md"
    assert doc["source_type"] == "markdown"
    assert doc["content_hash"] == expected_v1_hash
    assert doc["current_version"] == 1
    assert doc["is_confidential"] is True
    assert len(doc["versions"]) == 1

    # Duplicate content in same project scope returns 409
    dup_resp = await client.post(
        "/api/v1/documents/upload",
        headers=headers,
        data={"project_id": project_id},
        files={"file": ("atg_copy.md", v1_bytes, "text/markdown")},
    )
    assert dup_resp.status_code == 409
    assert dup_resp.json()["error"]["details"]["existing_document_id"] == doc_id

    # Project document_count reflects active uploaded doc
    proj_after = await client.get(f"/api/v1/projects/{project_id}", headers=headers)
    assert proj_after.json()["document_count"] == 1

    # Upload v2 revision
    v2_bytes = b"# ATG Architecture v2\nAdded Neo4j GraphRAG.\n"
    expected_v2_hash = hashlib.sha256(v2_bytes).hexdigest()
    ver_resp = await client.post(
        f"/api/v1/documents/{doc_id}/versions",
        headers=headers,
        files={"file": ("atg_architecture.md", v2_bytes, "text/markdown")},
    )
    assert ver_resp.status_code == 201
    v2_doc = ver_resp.json()
    assert v2_doc["current_version"] == 2
    assert v2_doc["content_hash"] == expected_v2_hash
    assert [v["version"] for v in v2_doc["versions"]] == [2, 1]
    assert v2_doc["versions"][0]["is_current"] is True
    assert v2_doc["versions"][1]["is_current"] is False

    # Re-uploading identical v2 bytes returns 409
    same_ver_resp = await client.post(
        f"/api/v1/documents/{doc_id}/versions",
        headers=headers,
        files={"file": ("atg_architecture.md", v2_bytes, "text/markdown")},
    )
    assert same_ver_resp.status_code == 409

    # Content endpoint serves v2 content safely
    content_resp = await client.get(f"/api/v1/documents/{doc_id}/content", headers=headers)
    assert content_resp.status_code == 200
    assert content_resp.content == v2_bytes
    assert content_resp.headers["x-content-type-options"] == "nosniff"

    # Update metadata (rename + unassign project)
    patch_resp = await client.patch(
        f"/api/v1/documents/{doc_id}",
        headers=headers,
        json={"title": "ATG Arch Final", "project_id": None, "is_confidential": False},
    )
    assert patch_resp.status_code == 200
    assert patch_resp.json()["title"] == "ATG Arch Final"
    assert patch_resp.json()["project_id"] is None
    assert patch_resp.json()["is_confidential"] is False

    # Soft delete removes blob from disk and records outbox deletion event
    del_resp = await client.delete(f"/api/v1/documents/{doc_id}", headers=headers)
    assert del_resp.status_code == 204
    assert (await client.get(f"/api/v1/documents/{doc_id}", headers=headers)).status_code == 404

    upload_files = await asyncio.to_thread(
        lambda: list(Path(test_settings.upload_dir).rglob("*.md"))
    )
    assert upload_files == []

    async with AsyncSession(db_engine) as session:
        events = (
            (
                await session.execute(
                    select(OutboxEvent)
                    .where(OutboxEvent.aggregate_id == doc_id)
                    .order_by(OutboxEvent.created_at.asc())
                )
            )
            .scalars()
            .all()
        )
        assert [e.event_type for e in events] == [
            "document.uploaded",
            "document.version_created",
            "document.metadata_updated",
            "document.deleted",
        ]


async def test_document_upload_security_and_isolation_guards(
    client: AsyncClient,
    test_settings: Settings,
    db_engine: AsyncEngine,
) -> None:
    _ = db_engine
    user_a = await _auth_headers(client, "seca@example.com")
    user_b = await _auth_headers(client, "secb@example.com")

    # Disallowed extension (.exe / .sh) rejected cleanly
    bad_ext = await client.post(
        "/api/v1/documents/upload",
        headers=user_a,
        files={"file": ("payload.sh", b"#!/bin/sh\necho hi\n", "text/x-shellscript")},
    )
    assert bad_ext.status_code == 422
    assert bad_ext.json()["error"]["code"] == "validation_error"

    # Empty file rejected cleanly
    empty_file = await client.post(
        "/api/v1/documents/upload",
        headers=user_a,
        files={"file": ("empty.txt", b"", "text/plain")},
    )
    assert empty_file.status_code == 422

    # HTML files are served as safe text/plain attachment (no inline XSS)
    html_upload = await client.post(
        "/api/v1/documents/upload",
        headers=user_a,
        files={"file": ("../../etc/passwd.html", b"<script>alert(1)</script>", "text/html")},
    )
    assert html_upload.status_code == 201
    html_doc = html_upload.json()
    # Basename sanitized, path traversal prevented
    assert html_doc["title"] == "passwd.html"
    html_content = await client.get(
        f"/api/v1/documents/{html_doc['id']}/content",
        headers=user_a,
    )
    assert html_content.status_code == 200
    assert html_content.headers["content-type"].startswith("text/plain")
    assert "attachment" in html_content.headers["content-disposition"]

    # User B cannot access User A's document or attach documents to User A's project
    proj_a = await client.post("/api/v1/projects", headers=user_a, json={"name": "Private A"})
    proj_a_id = proj_a.json()["id"]

    idor_upload = await client.post(
        "/api/v1/documents/upload",
        headers=user_b,
        data={"project_id": proj_a_id},
        files={"file": ("note.txt", b"hello", "text/plain")},
    )
    assert idor_upload.status_code == 404
    assert (
        await client.get(f"/api/v1/documents/{html_doc['id']}", headers=user_b)
    ).status_code == 404
    assert (
        await client.get(f"/api/v1/documents/{html_doc['id']}/content", headers=user_b)
    ).status_code == 404

    # Oversized upload rejected with 413 PayloadTooLargeError
    tiny_limit_settings = test_settings.model_copy(update={"max_upload_bytes": 10})
    small_app = create_app(settings_override=tiny_limit_settings)
    async with small_app.router.lifespan_context(small_app):
        transport = ASGITransport(app=small_app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as small_client:
            too_big = await small_client.post(
                "/api/v1/documents/upload",
                headers=user_a,
                files={"file": ("big.txt", b"0123456789ABCDEF", "text/plain")},
            )
            assert too_big.status_code == 413
            assert too_big.json()["error"]["code"] == "payload_too_large"
