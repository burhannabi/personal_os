"""Unit and integration tests for 4-type Memory Engine, supersession, merge, Qdrant sync & purge."""

import asyncio
import json
from pathlib import Path
from typing import Any
from uuid import UUID

import httpx
from httpx import ASGITransport, AsyncClient
from qdrant_client import AsyncQdrantClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from app.ai.ollama_client import OllamaClient
from app.core.config import Settings
from app.ingestion.vector_store import QdrantMemoryStore, QdrantVectorStore
from app.main import create_app
from app.memory.extractor import extract_memory_candidates
from app.models.audit import AuditLog


async def _auth_headers(client: AsyncClient, email: str) -> dict[str, str]:
    await client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "StrongPassword!123"},
    )
    login = await client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": "StrongPassword!123"},
    )
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


async def test_memory_extractor_covers_four_types_and_skips_questions() -> None:
    text = (
        "On December 1, the architecture switched to FastAPI.\n"
        "When importing a document, always extract metadata before chunking.\n"
        "Personal AI OS uses LangGraph for orchestration.\n"
        "What database do we use?\n"
    )
    cands = await extract_memory_candidates(text=text, has_project=False)
    types = {c.memory_type for c in cands}
    assert {"episodic", "procedural", "semantic"}.issubset(types)
    assert all("?" not in c.content for c in cands)

    proj_cands = await extract_memory_candidates(
        text="I decided to replace PostgreSQL with MongoDB for storage.",
        has_project=True,
    )
    assert len(proj_cands) == 1
    assert proj_cands[0].memory_type == "project"
    assert proj_cands[0].predicate == "uses_database"
    assert proj_cands[0].object == "MongoDB"
    assert proj_cands[0].replaces_object == "PostgreSQL"


async def test_memory_lifecycle_supersession_merge_qdrant_sync_and_purge(
    test_settings: Settings,
    db_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    _ = db_engine
    mem_settings = test_settings.model_copy(
        update={
            "upload_dir": str(tmp_path / "mem_uploads"),
            "qdrant_enabled": True,
            "ollama_enabled": True,
            "qdrant_collection_name": "mem_chunks_test",
            "qdrant_memory_collection_name": "mem_points_test",
        }
    )
    qdrant_mem = AsyncQdrantClient(":memory:")

    async def ollama_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "nomic-embed-text:latest"}]})
        if request.url.path == "/api/embed":
            body = json.loads(request.content.decode("utf-8"))
            items = body["input"] if isinstance(body["input"], list) else [body["input"]]
            vecs = [[1.0 if "mongodb" in str(x).lower() else 0.2, 0.4, 0.3, 0.1] for x in items]
            return httpx.Response(200, json={"embeddings": vecs})
        return httpx.Response(404)

    ollama = OllamaClient(
        base_url="http://127.0.0.1:11434",
        embed_model="nomic-embed-text",
        chat_model="llama3.2",
        transport=httpx.MockTransport(ollama_handler),
    )
    chunk_store = QdrantVectorStore(
        url="http://127.0.0.1:6333",
        collection_name="mem_chunks_test",
        enabled=True,
        client=qdrant_mem,
    )
    memory_store = QdrantMemoryStore(
        url="http://127.0.0.1:6333",
        collection_name="mem_points_test",
        enabled=True,
        client=qdrant_mem,
    )

    app = create_app(settings_override=mem_settings)
    try:
        async with app.router.lifespan_context(app):
            app.state.ollama_client = ollama
            app.state.vector_store = chunk_store
            app.state.memory_store = memory_store
            transport = ASGITransport(app=app)
            async with AsyncClient(transport=transport, base_url="http://testserver") as client:
                owner_headers = await _auth_headers(client, "mem-owner@example.com")
                other_headers = await _auth_headers(client, "mem-other@example.com")

                project = (
                    await client.post(
                        "/api/v1/projects",
                        headers=owner_headers,
                        json={"name": "Memory Core"},
                    )
                ).json()
                project_id = project["id"]

                # 1. Chat turn 1 auto-captures initial database decision + emits memories SSE event
                turn1 = await client.post(
                    "/api/v1/chat",
                    headers=owner_headers,
                    json={
                        "message": "I have decided to use PostgreSQL for database storage.",
                        "project_id": project_id,
                    },
                )
                assert turn1.status_code == 201
                async with client.stream(
                    "GET", f"/api/v1/chat/stream/{turn1.json()['run_id']}", headers=owner_headers
                ) as s1:
                    sse1 = (await s1.aread()).decode("utf-8")
                assert "event: memories" in sse1
                assert "PostgreSQL" in sse1

                active_after_1 = (
                    await client.get(
                        "/api/v1/memories",
                        params={"status": "active", "project_id": project_id},
                        headers=owner_headers,
                    )
                ).json()
                assert active_after_1["total"] == 1
                old_mem_id = active_after_1["items"][0]["id"]
                assert active_after_1["items"][0]["object"] == "PostgreSQL"
                assert len(active_after_1["items"][0]["evidence"]) == 1
                assert (await qdrant_mem.get_collection("mem_points_test")).points_count == 1

                # 2. Chat turn 2 supersedes PostgreSQL -> MongoDB and purges old Qdrant memory point
                turn2 = await client.post(
                    "/api/v1/chat",
                    headers=owner_headers,
                    json={
                        "message": "I decided to replace PostgreSQL with MongoDB for this app.",
                        "conversation_id": turn1.json()["conversation_id"],
                    },
                )
                assert turn2.status_code == 201
                async with client.stream(
                    "GET", f"/api/v1/chat/stream/{turn2.json()['run_id']}", headers=owner_headers
                ) as s2:
                    sse2 = (await s2.aread()).decode("utf-8")
                assert "event: memories" in sse2
                assert "MongoDB" in sse2

                superseded_list = (
                    await client.get(
                        "/api/v1/memories",
                        params={"status": "superseded"},
                        headers=owner_headers,
                    )
                ).json()
                assert superseded_list["total"] == 1
                assert superseded_list["items"][0]["id"] == old_mem_id
                assert superseded_list["items"][0]["valid_until"] is not None
                assert superseded_list["items"][0]["superseded_by"] is not None

                active_after_2 = (
                    await client.get(
                        "/api/v1/memories",
                        params={"status": "active"},
                        headers=owner_headers,
                    )
                ).json()
                assert active_after_2["total"] == 1
                assert active_after_2["items"][0]["object"] == "MongoDB"
                # Superseded PostgreSQL vector removed; only MongoDB remains active in Qdrant
                assert (await qdrant_mem.get_collection("mem_points_test")).points_count == 1

                # 3. Turn 3 question retrieves active MongoDB memory & verifies grounding
                turn3 = await client.post(
                    "/api/v1/chat",
                    headers=owner_headers,
                    json={
                        "message": "Which database does this project use?",
                        "conversation_id": turn1.json()["conversation_id"],
                    },
                )
                async with client.stream(
                    "GET", f"/api/v1/chat/stream/{turn3.json()['run_id']}", headers=owner_headers
                ) as s3:
                    sse3 = (await s3.aread()).decode("utf-8")
                assert "Loaded 1 long-term memories" in sse3
                assert "MongoDB" in sse3

                # 4. Repeating identical fact adds provenance evidence rather than duplicating row
                dup_ext = await client.post(
                    "/api/v1/memories/extract",
                    headers=owner_headers,
                    json={
                        "text": "We decided to replace PostgreSQL with MongoDB.",
                        "project_id": project_id,
                    },
                )
                assert dup_ext.status_code == 201
                assert dup_ext.json()["created_count"] == 0
                assert dup_ext.json()["updated_count"] == 1
                mongo_id = dup_ext.json()["items"][0]["id"]
                assert len(dup_ext.json()["items"][0]["evidence"]) == 2

                # 5. Manual creation + merge consolidation preserving combined provenance
                m1 = (
                    await client.post(
                        "/api/v1/memories",
                        headers=owner_headers,
                        json={
                            "memory_type": "semantic",
                            "subject": "User",
                            "predicate": "uses_editor",
                            "object": "Neovim",
                            "content": "User writes Python inside Neovim.",
                            "excerpt": "Editor preference 1",
                        },
                    )
                ).json()
                m2 = (
                    await client.post(
                        "/api/v1/memories",
                        headers=owner_headers,
                        json={
                            "memory_type": "semantic",
                            "subject": "User",
                            "predicate": "uses_terminal",
                            "object": "Ghostty",
                            "content": "User runs Ghostty with tmux.",
                            "excerpt": "Terminal setup note",
                        },
                    )
                ).json()
                merged = (
                    await client.post(
                        "/api/v1/memories/merge",
                        headers=owner_headers,
                        json={
                            "memory_ids": [m1["id"], m2["id"]],
                            "merged_content": (
                                "User develops Python using Neovim inside Ghostty + tmux."
                            ),
                            "memory_type": "semantic",
                        },
                    )
                ).json()
                assert len(merged["evidence"]) == 2
                assert len(merged["consolidated_from_json"]) == 2

                # 6. Toggle auto-extraction off -> new chat turn does not auto-extract
                toggle_off = await client.patch(
                    "/api/v1/memories/settings",
                    headers=owner_headers,
                    json={"auto_memory_extraction": False},
                )
                assert toggle_off.status_code == 200
                assert toggle_off.json()["auto_memory_extraction"] is False

                turn_no_cap = await client.post(
                    "/api/v1/chat",
                    headers=owner_headers,
                    json={"message": "Always verify backups after migration."},
                )
                async with client.stream(
                    "GET",
                    f"/api/v1/chat/stream/{turn_no_cap.json()['run_id']}",
                    headers=owner_headers,
                ) as s_off:
                    sse_off = (await s_off.aread()).decode("utf-8")
                assert "event: memories" not in sse_off

                # 7. Cross-user isolation, export JSON, single delete & purge-all
                assert (
                    await client.patch(
                        f"/api/v1/memories/{mongo_id}",
                        headers=other_headers,
                        json={"status": "disabled"},
                    )
                ).status_code == 404

                export_data: dict[str, Any] = (
                    await client.get("/api/v1/memories/export", headers=owner_headers)
                ).json()
                assert export_data["total"] >= 3

                assert (
                    await client.delete(f"/api/v1/memories/{merged['id']}", headers=owner_headers)
                ).status_code == 204
                await asyncio.sleep(0.2)

                # Purge all remaining user memories -> removes SQL rows and Qdrant points
                assert (
                    await client.delete("/api/v1/memories", headers=owner_headers)
                ).status_code == 204
                await asyncio.sleep(0.2)

                after_purge = (await client.get("/api/v1/memories", headers=owner_headers)).json()
                assert after_purge["total"] == 0
                assert (await qdrant_mem.get_collection("mem_points_test")).points_count == 0

                hits = await memory_store.search_memories(
                    user_id=UUID(project["user_id"]),
                    query_vector=[1.0, 0.4, 0.3, 0.1],
                    limit=10,
                )
                assert hits == []

                # Verify audit recorded lifecycle actions cleanly
                session_factory = async_sessionmaker(db_engine, expire_on_commit=False)
                async with session_factory() as sql_session:
                    actions = set(
                        (await sql_session.execute(select(AuditLog.action))).scalars().all()
                    )
                    assert {
                        "memory.create",
                        "memory.supersede",
                        "memory.merge",
                        "memory.export",
                        "memory.delete",
                        "memory.purge_all",
                    }.issubset(actions)
    finally:
        await qdrant_mem.close()
