"""Integration tests for chat turns, SSE streaming, Last-Event-ID replay, and isolation."""

import json
from typing import Any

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


def _parse_sse_frames(raw_text: str) -> list[tuple[int, str, dict[str, Any]]]:
    frames: list[tuple[int, str, dict[str, Any]]] = []
    for block in raw_text.strip().split("\n\n"):
        if not block or block.startswith(":"):
            continue
        event_id = 0
        event_type = ""
        data: dict[str, Any] = {}
        for line in block.splitlines():
            if line.startswith("id: "):
                event_id = int(line[4:])
            elif line.startswith("event: "):
                event_type = line[7:]
            elif line.startswith("data: "):
                data = json.loads(line[6:])
        frames.append((event_id, event_type, data))
    return frames


async def test_chat_turn_sse_stream_citations_and_replay(client: AsyncClient) -> None:
    headers = await _auth_headers(client, "chatuser@example.com")

    # Seed project + document so Phase 1 context lookup finds a real library citation
    proj_resp = await client.post(
        "/api/v1/projects",
        headers=headers,
        json={"name": "ATG Core"},
    )
    project_id = proj_resp.json()["id"]

    upload_resp = await client.post(
        "/api/v1/documents/upload",
        headers=headers,
        data={"project_id": project_id},
        files={"file": ("atg_architecture.md", b"# ATG\nPostgreSQL + Qdrant\n", "text/markdown")},
    )
    assert upload_resp.status_code == 201
    doc_id = upload_resp.json()["id"]

    # Turn 1 creates conversation and starts background SSE run
    chat_resp = await client.post(
        "/api/v1/chat",
        headers=headers,
        json={"message": "Summarize my atg_architecture status", "project_id": project_id},
    )
    assert chat_resp.status_code == 201
    start_data = chat_resp.json()
    conversation_id = start_data["conversation_id"]
    run_id = start_data["run_id"]
    assert start_data["status"] == "running"
    assert start_data["user_message"]["role"] == "user"

    # Stream full SSE output
    stream_resp = await client.get(f"/api/v1/chat/stream/{run_id}", headers=headers)
    assert stream_resp.status_code == 200
    assert stream_resp.headers["content-type"].startswith("text/event-stream")

    frames = _parse_sse_frames(stream_resp.text)
    event_types = [ev for _, ev, _ in frames]
    assert "step" in event_types
    assert "token" in event_types
    assert "citations" in event_types
    assert event_types[-1] == "done"

    # Sequence numbers strictly increase starting at 1
    seq_ids = [seq for seq, _, _ in frames]
    assert seq_ids == list(range(1, len(frames) + 1))

    streamed_text = "".join(data["delta"] for _, ev, data in frames if ev == "token")
    assert "atg_architecture.md" in streamed_text

    # Reconnect with Last-Event-ID=2 replays only remaining frames (> 2)
    replay_resp = await client.get(
        f"/api/v1/chat/stream/{run_id}",
        headers={**headers, "Last-Event-ID": "2"},
    )
    assert replay_resp.status_code == 200
    replay_frames = _parse_sse_frames(replay_resp.text)
    assert [seq for seq, _, _ in replay_frames] == list(range(3, len(frames) + 1))

    # Turn 2 continues the same conversation
    turn2_resp = await client.post(
        "/api/v1/chat",
        headers=headers,
        json={"message": "Follow up question", "conversation_id": conversation_id},
    )
    assert turn2_resp.status_code == 201
    run2_id = turn2_resp.json()["run_id"]
    stream2_resp = await client.get(f"/api/v1/chat/stream/{run2_id}", headers=headers)
    assert stream2_resp.status_code == 200

    # Verify full persisted conversation history and citations
    conv_detail = await client.get(f"/api/v1/conversations/{conversation_id}", headers=headers)
    assert conv_detail.status_code == 200
    detail = conv_detail.json()
    assert detail["message_count"] == 4
    assert [m["role"] for m in detail["messages"]] == ["user", "assistant", "user", "assistant"]
    assert detail["messages"][1]["content"] == streamed_text
    assert detail["messages"][1]["citations_json"][0]["document_id"] == doc_id

    # Conversation list, rename, and delete
    list_resp = await client.get("/api/v1/conversations", headers=headers)
    assert list_resp.status_code == 200
    assert list_resp.json()["total"] == 1

    patch_resp = await client.patch(
        f"/api/v1/conversations/{conversation_id}",
        headers=headers,
        json={"title": "ATG Architecture Review"},
    )
    assert patch_resp.status_code == 200
    assert patch_resp.json()["title"] == "ATG Architecture Review"

    del_resp = await client.delete(f"/api/v1/conversations/{conversation_id}", headers=headers)
    assert del_resp.status_code == 204
    assert (
        await client.get(f"/api/v1/conversations/{conversation_id}", headers=headers)
    ).status_code == 404


async def test_conversations_and_runs_are_isolated_per_user(client: AsyncClient) -> None:
    user_a = await _auth_headers(client, "chata@example.com")
    user_b = await _auth_headers(client, "chatb@example.com")

    chat_a = await client.post(
        "/api/v1/chat",
        headers=user_a,
        json={"message": "Private architectural thoughts"},
    )
    conv_id = chat_a.json()["conversation_id"]
    run_id = chat_a.json()["run_id"]
    # Drain A's stream cleanly
    await client.get(f"/api/v1/chat/stream/{run_id}", headers=user_a)

    # User B cannot access A's stream, conversation, or append to A's conversation
    assert (await client.get(f"/api/v1/chat/stream/{run_id}", headers=user_b)).status_code == 404
    assert (await client.get(f"/api/v1/conversations/{conv_id}", headers=user_b)).status_code == 404
    assert (
        await client.post(
            "/api/v1/chat",
            headers=user_b,
            json={"message": "Inject", "conversation_id": conv_id},
        )
    ).status_code == 404
    assert (
        await client.delete(f"/api/v1/conversations/{conv_id}", headers=user_b)
    ).status_code == 404
