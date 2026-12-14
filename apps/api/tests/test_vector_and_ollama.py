"""Integration and unit tests for Ollama client, Qdrant vector sync, Hybrid RRF, and RAG chat."""

import asyncio
import json
from pathlib import Path
from typing import Any
from uuid import UUID

import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from qdrant_client import AsyncQdrantClient
from sqlalchemy.ext.asyncio import AsyncEngine

from app.ai.ollama_client import OllamaClient, OllamaUnavailableError
from app.core.config import Settings
from app.ingestion.vector_store import QdrantVectorStore
from app.main import create_app


def _topic_embedding(text: str) -> list[float]:
    lowered = text.lower()
    v0 = 1.0 if any(k in lowered for k in ("qdrant", "vector", "semantic", "concept")) else 0.05
    v1 = 1.0 if any(k in lowered for k in ("postgresql", "sql", "database", "atg-777")) else 0.05
    v2 = 1.0 if any(k in lowered for k in ("secret", "rbac", "security", "auth")) else 0.05
    v3 = 1.0 if any(k in lowered for k in ("docker", "kubernetes", "deploy")) else 0.05
    norm = float((v0 * v0 + v1 * v1 + v2 * v2 + v3 * v3) ** 0.5)
    return [v0 / norm, v1 / norm, v2 / norm, v3 / norm]


def _make_mock_ollama_transport(
    *,
    available_models: list[str] | None = None,
    fail_embed: bool = False,
    fail_chat: bool = False,
    chat_reply: str = "Synthesized answer grounded in [rag_notes.md, Semantic Layer].",
    captured_chat_requests: list[dict[str, Any]] | None = None,
) -> httpx.MockTransport:
    models = (
        available_models
        if available_models is not None
        else ["nomic-embed-text:latest", "llama3.2:latest"]
    )

    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(
                200,
                json={"models": [{"name": m} for m in models]},
            )
        if request.url.path == "/api/embed":
            if fail_embed:
                return httpx.Response(503, json={"error": "embed backend down"})
            body = json.loads(request.content.decode("utf-8"))
            raw_input = body.get("input", [])
            inputs = raw_input if isinstance(raw_input, list) else [raw_input]
            return httpx.Response(
                200,
                json={"embeddings": [_topic_embedding(str(item)) for item in inputs]},
            )
        if request.url.path == "/api/chat":
            body = json.loads(request.content.decode("utf-8"))
            if captured_chat_requests is not None:
                captured_chat_requests.append(body)
            if fail_chat:
                return httpx.Response(404, json={"error": "model not found"})
            midpoint = max(1, len(chat_reply) // 2)
            lines = [
                json.dumps({"message": {"role": "assistant", "content": chat_reply[:midpoint]}}),
                json.dumps(
                    {
                        "message": {"role": "assistant", "content": chat_reply[midpoint:]},
                        "done": True,
                    }
                ),
            ]
            return httpx.Response(
                200,
                content=("\n".join(lines) + "\n").encode("utf-8"),
                headers={"content-type": "application/x-ndjson"},
            )
        return httpx.Response(404, json={"error": "not found"})

    return httpx.MockTransport(handler)


async def _register_login(client: AsyncClient, email: str) -> dict[str, str]:
    await client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "StrongPassword!123"},
    )
    login = await client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": "StrongPassword!123"},
    )
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


async def _wait_indexed(
    client: AsyncClient, doc_id: str, headers: dict[str, str]
) -> dict[str, Any]:
    for _ in range(40):
        resp = await client.get(f"/api/v1/documents/{doc_id}", headers=headers)
        assert resp.status_code == 200
        body: dict[str, Any] = resp.json()
        if body["index_status"] in {"indexed", "failed"}:
            return body
        await asyncio.sleep(0.05)
    raise AssertionError(f"Document {doc_id} remained pending indexing")


async def test_ollama_client_health_embed_and_stream_chat() -> None:
    transport = _make_mock_ollama_transport(available_models=["nomic-embed-text:latest"])
    client = OllamaClient(
        base_url="http://127.0.0.1:11434",
        embed_model="nomic-embed-text",
        chat_model="llama3.2",
        transport=transport,
    )
    health = await client.health()
    assert health.reachable is True
    assert health.embed_model_available is True
    assert health.chat_model_available is False

    vecs = await client.embed_texts(["qdrant vector engine", "postgresql database"])
    assert len(vecs) == 2
    assert len(vecs[0]) == 4

    chunks: list[str] = []
    async for delta in client.stream_chat([{"role": "user", "content": "hi"}]):
        chunks.append(delta)
    assert "".join(chunks) == "Synthesized answer grounded in [rag_notes.md, Semantic Layer]."

    down_client = OllamaClient(
        base_url="http://127.0.0.1:11434",
        embed_model="nomic-embed-text",
        chat_model="llama3.2",
        transport=_make_mock_ollama_transport(fail_embed=True, fail_chat=True),
    )
    with pytest.raises(OllamaUnavailableError):
        await down_client.embed_query("test")
    with pytest.raises(OllamaUnavailableError):
        async for _ in down_client.stream_chat([{"role": "user", "content": "hi"}]):
            pass


async def test_hybrid_rrf_qdrant_lifecycle_and_ollama_rag_chat(
    test_settings: Settings,
    db_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    _ = db_engine
    rag_settings = test_settings.model_copy(
        update={
            "upload_dir": str(tmp_path / "rag_uploads"),
            "qdrant_enabled": True,
            "ollama_enabled": True,
            "qdrant_collection_name": "rag_test_chunks",
        }
    )
    qdrant_mem = AsyncQdrantClient(":memory:")
    captured_chats: list[dict[str, Any]] = []
    ollama = OllamaClient(
        base_url="http://127.0.0.1:11434",
        embed_model="nomic-embed-text",
        chat_model="llama3.2",
        transport=_make_mock_ollama_transport(captured_chat_requests=captured_chats),
    )
    vector_store = QdrantVectorStore(
        url="http://127.0.0.1:6333",
        collection_name="rag_test_chunks",
        enabled=True,
        client=qdrant_mem,
    )

    app = create_app(settings_override=rag_settings)
    try:
        async with app.router.lifespan_context(app):
            app.state.ollama_client = ollama
            app.state.vector_store = vector_store
            transport = ASGITransport(app=app)
            async with AsyncClient(transport=transport, base_url="http://testserver") as client:
                # 1. Verify /api/v1/health/ai reports Qdrant & Ollama readiness cleanly
                ai_health = (await client.get("/api/v1/health/ai")).json()
                assert ai_health["qdrant"]["reachable"] is True
                assert ai_health["ollama"]["reachable"] is True
                assert ai_health["ollama"]["embed_model_available"] is True
                assert ai_health["ollama"]["chat_model_available"] is True

                owner_headers = await _register_login(client, "rag-owner@example.com")
                other_headers = await _register_login(client, "rag-other@example.com")

                proj = (
                    await client.post(
                        "/api/v1/projects",
                        headers=owner_headers,
                        json={"name": "Hybrid RAG Project"},
                    )
                ).json()
                project_id = proj["id"]

                # Upload doc A with "Qdrant" terminology + doc B (multi-section confidential)
                doc_a_resp = await client.post(
                    "/api/v1/documents/upload",
                    headers=owner_headers,
                    data={"project_id": project_id},
                    files={
                        "file": (
                            "rag_notes.md",
                            b"# Semantic Layer\nEmbeddings live inside Qdrant for ATG-777.\n",
                            "text/markdown",
                        )
                    },
                )
                assert doc_a_resp.status_code == 201
                doc_a_id = doc_a_resp.json()["id"]

                doc_b_resp = await client.post(
                    "/api/v1/documents/upload",
                    headers=owner_headers,
                    data={"project_id": project_id, "is_confidential": "true"},
                    files={
                        "file": (
                            "secret_auth.md",
                            (
                                b"# Security Policy\nConfidential auth secret handling.\n\n"
                                b"## Token Rotation\nRBAC enforcement details.\n"
                            ),
                            "text/markdown",
                        )
                    },
                )
                assert doc_b_resp.status_code == 201
                doc_b_id = doc_b_resp.json()["id"]

                assert (await _wait_indexed(client, doc_a_id, owner_headers))[
                    "index_status"
                ] == "indexed"
                assert (await _wait_indexed(client, doc_b_id, owner_headers))[
                    "index_status"
                ] == "indexed"

                # Qdrant has 3 points total (1 for doc_a, 2 for doc_b)
                q_info = await qdrant_mem.get_collection("rag_test_chunks")
                assert q_info.points_count == 3

                # 2. Pure semantic query (not in rag_notes.md text, but aligned vector axis)
                sem_resp = await client.get(
                    "/api/v1/search",
                    params={"q": "concept", "mode": "semantic"},
                    headers=owner_headers,
                )
                assert sem_resp.status_code == 200
                sem_body = sem_resp.json()
                assert sem_body["mode_used"] == "semantic"
                assert sem_body["semantic_available"] is True
                assert sem_body["items"][0]["document_id"] == doc_a_id
                assert sem_body["items"][0]["match_sources"] == ["semantic"]
                assert sem_body["items"][0]["semantic_score"] is not None

                # 3. Hybrid RRF search matches BOTH lexical and semantic for "ATG-777"
                hyb_resp = await client.get(
                    "/api/v1/search",
                    params={"q": "ATG-777", "mode": "hybrid"},
                    headers=owner_headers,
                )
                assert hyb_resp.status_code == 200
                hyb_body = hyb_resp.json()
                assert hyb_body["mode_used"] == "hybrid"
                assert hyb_body["items"][0]["document_id"] == doc_a_id
                assert set(hyb_body["items"][0]["match_sources"]) == {"lexical", "semantic"}
                assert hyb_body["items"][0]["lexical_score"] is not None
                assert hyb_body["items"][0]["semantic_score"] is not None

                # 4. Cross-user & confidentiality isolation across Qdrant + RRF
                assert (
                    await client.get(
                        "/api/v1/search",
                        params={"q": "concept", "mode": "hybrid"},
                        headers=other_headers,
                    )
                ).json()["total"] == 0

                filtered_conf = (
                    await client.get(
                        "/api/v1/search",
                        params={"q": "secret", "mode": "semantic", "include_confidential": "false"},
                        headers=owner_headers,
                    )
                ).json()
                assert all(item["document_id"] != doc_b_id for item in filtered_conf["items"])

                # 5. Update confidentiality on doc_b -> false syncs payload in Qdrant
                patch_resp = await client.patch(
                    f"/api/v1/documents/{doc_b_id}",
                    headers=owner_headers,
                    json={"is_confidential": False},
                )
                assert patch_resp.status_code == 200
                await asyncio.sleep(0.25)
                revealed = (
                    await client.get(
                        "/api/v1/search",
                        params={"q": "secret", "mode": "semantic", "include_confidential": "false"},
                        headers=owner_headers,
                    )
                ).json()
                assert any(item["document_id"] == doc_b_id for item in revealed["items"])

                # 6. Upload revision v2 for doc_b collapsing 2 chunks down to 1 -> prunes point
                ver_resp = await client.post(
                    f"/api/v1/documents/{doc_b_id}/versions",
                    headers=owner_headers,
                    files={
                        "file": (
                            "secret_auth.md",
                            b"# Security Policy\nConsolidated RBAC guide.\n",
                            "text/markdown",
                        )
                    },
                )
                assert ver_resp.status_code == 201
                assert (await _wait_indexed(client, doc_b_id, owner_headers))[
                    "index_status"
                ] == "indexed"
                assert (await qdrant_mem.get_collection("rag_test_chunks")).points_count == 2

                # 7. AI Workspace chat streams live Ollama RAG response grounded in Hybrid retrieval
                chat_resp = await client.post(
                    "/api/v1/chat",
                    headers=owner_headers,
                    json={
                        "message": "Explain the concept behind ATG-777",
                        "project_id": project_id,
                    },
                )
                assert chat_resp.status_code == 201
                run_id = chat_resp.json()["run_id"]
                conv_id = chat_resp.json()["conversation_id"]

                async with client.stream(
                    "GET",
                    f"/api/v1/chat/stream/{run_id}",
                    headers=owner_headers,
                ) as stream:
                    assert stream.status_code == 200
                    sse_raw = (await stream.aread()).decode("utf-8")

                assert "Hybrid RAG matched" in sse_raw
                assert "Synthesized answer grounded in " in sse_raw
                assert "[rag_notes.md, Semantic Layer]." in sse_raw
                assert "ATG-777" in sse_raw
                assert len(captured_chats) == 1
                assert "Retrieved Evidence:" in captured_chats[0]["messages"][-1]["content"]

                conv_detail = (
                    await client.get(f"/api/v1/conversations/{conv_id}", headers=owner_headers)
                ).json()
                assistant_msg = conv_detail["messages"][1]
                assert assistant_msg["content"] == (
                    "Synthesized answer grounded in [rag_notes.md, Semantic Layer]."
                )
                assert assistant_msg["citations_json"][0]["chunk_id"] is not None

                # 8. Cascading deletion removes doc_a vectors from Qdrant completely
                del_resp = await client.delete(
                    f"/api/v1/documents/{doc_a_id}", headers=owner_headers
                )
                assert del_resp.status_code == 204
                await asyncio.sleep(0.25)
                assert (await qdrant_mem.get_collection("rag_test_chunks")).points_count == 1
                # Direct chunk filter in Qdrant must be 0
                hits_after_del = await vector_store.search_dense(
                    user_id=UUID(proj["user_id"]),
                    query_vector=_topic_embedding("concept"),
                    limit=10,
                )
                assert all(str(h.document_id) != doc_a_id for h in hits_after_del)
    finally:
        await qdrant_mem.close()


async def test_hybrid_search_degrades_gracefully_when_ollama_offline(
    test_settings: Settings,
    db_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    _ = db_engine
    degraded_settings = test_settings.model_copy(
        update={
            "upload_dir": str(tmp_path / "degraded_uploads"),
            "qdrant_enabled": True,
            "ollama_enabled": True,
            "qdrant_collection_name": "rag_degraded_test",
        }
    )
    qdrant_mem = AsyncQdrantClient(":memory:")
    broken_ollama = OllamaClient(
        base_url="http://127.0.0.1:11434",
        embed_model="nomic-embed-text",
        chat_model="llama3.2",
        transport=_make_mock_ollama_transport(fail_embed=True, fail_chat=True),
    )
    vector_store = QdrantVectorStore(
        url="http://127.0.0.1:6333",
        collection_name="rag_degraded_test",
        enabled=True,
        client=qdrant_mem,
    )

    app = create_app(settings_override=degraded_settings)
    try:
        async with app.router.lifespan_context(app):
            app.state.ollama_client = broken_ollama
            app.state.vector_store = vector_store
            transport = ASGITransport(app=app)
            async with AsyncClient(transport=transport, base_url="http://testserver") as client:
                headers = await _register_login(client, "degraded@example.com")
                upload = await client.post(
                    "/api/v1/documents/upload",
                    headers=headers,
                    files={
                        "file": (
                            "resilient.md",
                            b"# Offline Test\nPostgreSQL FTS works for ATG-909 even offline.\n",
                            "text/markdown",
                        )
                    },
                )
                assert upload.status_code == 201
                doc = await _wait_indexed(client, upload.json()["id"], headers)
                assert doc["index_status"] == "indexed"

                search = await client.get(
                    "/api/v1/search",
                    params={"q": "ATG-909", "mode": "hybrid"},
                    headers=headers,
                )
                assert search.status_code == 200
                body = search.json()
                assert body["mode_used"] == "lexical_fallback"
                assert body["lexical_available"] is True
                assert body["semantic_available"] is False
                assert body["degraded_reason"] is not None
                assert body["total"] == 1
                assert body["items"][0]["match_sources"] == ["lexical"]
    finally:
        await qdrant_mem.close()
