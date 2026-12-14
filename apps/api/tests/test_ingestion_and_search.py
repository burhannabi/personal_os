"""Integration tests for outbox indexing, FTS search, chunk API, and chat citations."""

import asyncio
from pathlib import Path
from typing import Any

import pymupdf
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.ingestion.indexer import drain_outbox
from app.models.document import Chunk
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
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


def _make_pdf_bytes(pages: list[tuple[str, str]]) -> bytes:
    pdf_lib: Any = pymupdf
    doc = pdf_lib.open()
    for heading, body in pages:
        page = doc.new_page()
        page.insert_text((72, 72), heading, fontsize=18)
        page.insert_text((72, 110), body, fontsize=11)
    data = bytes(doc.tobytes())
    doc.close()
    return data


async def _wait_until_indexed(
    client: AsyncClient,
    headers: dict[str, str],
    doc_id: str,
    *,
    expected_statuses: set[str] | None = None,
) -> dict[str, object]:
    targets = expected_statuses or {"indexed", "failed"}
    for _ in range(40):
        resp = await client.get(f"/api/v1/documents/{doc_id}", headers=headers)
        if resp.status_code == 200 and resp.json()["index_status"] in targets:
            return dict(resp.json())
        await asyncio.sleep(0.05)
    raise AssertionError(f"Document {doc_id} did not reach status {targets}")


async def test_outbox_indexing_search_and_chat_chunk_citations(
    client: AsyncClient,
    db_engine: AsyncEngine,
) -> None:
    headers = await _auth_headers(client, "searcher@example.com")
    other_headers = await _auth_headers(client, "intruder@example.com")

    proj_resp = await client.post(
        "/api/v1/projects",
        headers=headers,
        json={"name": "ATG Search"},
    )
    project_id = proj_resp.json()["id"]

    # 1. Upload real multi-page PDF + confidential Markdown file
    pdf_bytes = _make_pdf_bytes(
        [
            ("System Architecture", "The backend service runs FastAPI with async SQLAlchemy."),
            ("Database Design", "Canonical storage uses PostgreSQL and exact ticket ATG-1042."),
        ]
    )
    pdf_upload = await client.post(
        "/api/v1/documents/upload",
        headers=headers,
        data={"project_id": project_id},
        files={"file": ("atg_design.pdf", pdf_bytes, "application/pdf")},
    )
    assert pdf_upload.status_code == 201
    pdf_id = pdf_upload.json()["id"]

    secret_md = b"# Secret Plan\nInternal migration roadmap uses Qdrant vector index.\n"
    md_upload = await client.post(
        "/api/v1/documents/upload",
        headers=headers,
        data={"project_id": project_id, "is_confidential": "true"},
        files={"file": ("secret_plan.md", secret_md, "text/markdown")},
    )
    assert md_upload.status_code == 201
    md_id = md_upload.json()["id"]

    # Background outbox drain transitions both documents to indexed
    pdf_detail = await _wait_until_indexed(client, headers, pdf_id)
    assert pdf_detail["index_status"] == "indexed"
    md_detail = await _wait_until_indexed(client, headers, md_id)
    assert md_detail["index_status"] == "indexed"

    # 2. Verify chunks endpoint returns page & section metadata
    chunks_resp = await client.get(f"/api/v1/documents/{pdf_id}/chunks", headers=headers)
    assert chunks_resp.status_code == 200
    chunks_data = chunks_resp.json()
    assert chunks_data["total"] >= 2
    assert any(c["page_start"] == 2 and "ATG-1042" in c["content"] for c in chunks_data["items"])

    # 3. Lexical FTS + exact identifier search
    exact_search = await client.get("/api/v1/search?q=ATG-1042", headers=headers)
    assert exact_search.status_code == 200
    assert exact_search.json()["total"] == 1
    hit = exact_search.json()["items"][0]
    assert hit["document_id"] == pdf_id
    assert hit["page_start"] == 2
    assert hit["section"] == "Database Design"

    # Confidentiality filter hides confidential docs when include_confidential=false
    secret_search_all = await client.get("/api/v1/search?q=Qdrant", headers=headers)
    assert secret_search_all.json()["total"] == 1
    secret_search_filtered = await client.get(
        "/api/v1/search?q=Qdrant&include_confidential=false",
        headers=headers,
    )
    assert secret_search_filtered.json()["total"] == 0

    # Cross-user isolation on search, chunks, and reindex
    assert (await client.get("/api/v1/search?q=ATG-1042", headers=other_headers)).json()[
        "total"
    ] == 0
    assert (
        await client.get(f"/api/v1/documents/{pdf_id}/chunks", headers=other_headers)
    ).status_code == 404
    assert (
        await client.post(f"/api/v1/documents/{pdf_id}/reindex", headers=other_headers)
    ).status_code == 404

    # 4. AI Workspace chat uses lexical chunk retrieval and emits page/section citations
    chat_resp = await client.post(
        "/api/v1/chat",
        headers=headers,
        json={"message": "What database does ATG-1042 use?", "project_id": project_id},
    )
    assert chat_resp.status_code == 201
    run_id = chat_resp.json()["run_id"]
    conv_id = chat_resp.json()["conversation_id"]

    stream_resp = await client.get(f"/api/v1/chat/stream/{run_id}", headers=headers)
    assert stream_resp.status_code == 200
    assert "event: citations" in stream_resp.text
    assert "Database Design" in stream_resp.text

    conv_detail = await client.get(f"/api/v1/conversations/{conv_id}", headers=headers)
    citations = conv_detail.json()["messages"][1]["citations_json"]
    assert citations[0]["document_id"] == pdf_id
    assert citations[0]["chunk_id"] is not None
    assert citations[0]["section"] == "Database Design"
    assert citations[0]["page_start"] == 2

    # 5. Re-index works cleanly and delete cascades chunks via outbox
    reindex_resp = await client.post(f"/api/v1/documents/{pdf_id}/reindex", headers=headers)
    assert reindex_resp.status_code == 200
    await _wait_until_indexed(client, headers, pdf_id)

    del_resp = await client.delete(f"/api/v1/documents/{pdf_id}", headers=headers)
    assert del_resp.status_code == 204
    for _ in range(30):
        async with AsyncSession(db_engine) as session:
            remaining = (
                (await session.execute(select(Chunk).where(Chunk.document_id == pdf_id)))
                .scalars()
                .all()
            )
            if not remaining:
                break
        await asyncio.sleep(0.05)
    assert remaining == []


async def test_corrupted_pdf_marks_failed_and_schedules_retry(
    client: AsyncClient,
    db_engine: AsyncEngine,
    test_settings: Settings,
) -> None:
    headers = await _auth_headers(client, "corrupt@example.com")

    bad_upload = await client.post(
        "/api/v1/documents/upload",
        headers=headers,
        files={"file": ("broken.pdf", b"not-a-valid-pdf", "application/pdf")},
    )
    assert bad_upload.status_code == 201
    doc_id = bad_upload.json()["id"]

    failed_detail = await _wait_until_indexed(
        client,
        headers,
        doc_id,
        expected_statuses={"failed"},
    )
    assert failed_detail["index_status"] == "failed"

    async with AsyncSession(db_engine) as session:
        event = (
            await session.execute(select(OutboxEvent).where(OutboxEvent.aggregate_id == doc_id))
        ).scalar_one()
        assert event.status == "failed"
        assert event.retry_count == 1
        assert event.next_retry_at is not None

    # Direct drain call respects next_retry_at backoff and does not re-claim immediately
    session_factory = async_sessionmaker(bind=db_engine, expire_on_commit=False)
    drained = await drain_outbox(session_factory=session_factory, settings=test_settings)
    assert drained == 0
    _ = Path(test_settings.upload_dir)
