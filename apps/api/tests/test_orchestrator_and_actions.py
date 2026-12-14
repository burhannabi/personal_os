"""Tests for ModelRouter, selective LangGraph routing, checkpoints, and HITL actions."""

import json
from pathlib import Path
from uuid import UUID

from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from app.agents.orchestrator import classify_intent_and_plan
from app.ai.model_router import ModelRouter
from app.ai.ollama_client import OllamaClient
from app.core.config import Settings
from app.models.action import AgentCheckpoint, ProposedAction, TaskItem
from app.models.audit import AuditLog
from app.models.conversation import ChatRun


def _join_sse_tokens(sse: str) -> str:
    parts: list[str] = []
    for block in sse.split("\n\n"):
        if "event: token" not in block:
            continue
        for line in block.splitlines():
            if line.startswith("data: "):
                parts.append(str(json.loads(line[6:]).get("delta") or ""))
    return "".join(parts)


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


def test_model_router_and_selective_intent_classification(tmp_path: Path) -> None:
    default_settings = Settings(
        environment="test",
        upload_dir=str(tmp_path),
        ollama_chat_model="qwen3:4b",
        ollama_embed_model="nomic-embed-text",
        jwt_secret_key="test-only-secret-key-at-least-32-characters-long",
    )
    router = ModelRouter(default_settings)
    assert router.get_model("classification") == "qwen3:4b"
    assert router.get_model("reasoning") == "qwen3:4b"
    assert router.get_model("verification") == "qwen3:4b"
    assert router.get_model("embedding") == "nomic-embed-text"

    override_settings = Settings(
        environment="test",
        upload_dir=str(tmp_path),
        ollama_chat_model="llama3.2",
        ollama_classification_model="llama3.2:1b",
        ollama_verification_model="qwen2.5:3b",
        jwt_secret_key="test-only-secret-key-at-least-32-characters-long",
    )
    override_router = ModelRouter(override_settings)
    base_client = OllamaClient(
        base_url="http://127.0.0.1:11434",
        embed_model="nomic-embed-text",
        chat_model="llama3.2",
        enabled=False,
    )
    assert override_router.client_for("classification", base_client=base_client)._chat_model == (
        "llama3.2:1b"
    )
    assert override_router.client_for("verification", base_client=base_client)._chat_model == (
        "qwen2.5:3b"
    )

    intent_mem, plan_mem, draft_mem = classify_intent_and_plan(
        "What do you remember about my editor?"
    )
    assert intent_mem == "memory_lookup"
    assert plan_mem == ["memory"]
    assert draft_mem is None

    intent_tl, plan_tl, _ = classify_intent_and_plan("What changed in my database stack over time?")
    assert intent_tl == "timeline_query"
    assert plan_tl == ["memory", "timeline", "research"]

    intent_gr, plan_gr, _ = classify_intent_and_plan("Show related projects and dependencies")
    assert intent_gr == "graph_discovery"
    assert plan_gr == ["memory", "research", "graph"]

    intent_act, plan_act, draft_act = classify_intent_and_plan(
        "Create a task to implement JWT rotation urgent"
    )
    assert intent_act == "action_request"
    assert plan_act == ["memory", "research", "planning"]
    assert draft_act is not None
    assert draft_act.action_type == "create_task"
    assert draft_act.payload["priority"] == "high"


async def test_selective_routing_checkpoints_hitl_approval_reject_and_tasks(
    client: AsyncClient,
    db_engine: AsyncEngine,
) -> None:
    owner_headers = await _auth_headers(client, "orch-owner@example.com")
    other_headers = await _auth_headers(client, "orch-other@example.com")

    # Seed memory history (initial PostgreSQL -> superseded by MongoDB) & editor preference
    await client.post(
        "/api/v1/memories",
        headers=owner_headers,
        json={
            "memory_type": "semantic",
            "subject": "User",
            "predicate": "uses_editor",
            "object": "Neovim",
            "content": "User edits Python in Neovim.",
        },
    )
    await client.post(
        "/api/v1/memories/extract",
        headers=owner_headers,
        json={"text": "We use PostgreSQL as our database."},
    )
    await client.post(
        "/api/v1/memories/extract",
        headers=owner_headers,
        json={"text": "We decided to replace PostgreSQL with MongoDB."},
    )

    # 1. Pure memory_lookup executes only ["memory"], skipping research/timeline/graph/planning
    mem_turn = await client.post(
        "/api/v1/chat",
        headers=owner_headers,
        json={"message": "What do you remember about my editor?"},
    )
    assert mem_turn.status_code == 201
    mem_run_id = mem_turn.json()["run_id"]
    async with client.stream(
        "GET", f"/api/v1/chat/stream/{mem_run_id}", headers=owner_headers
    ) as s_mem:
        sse_mem = (await s_mem.aread()).decode("utf-8")
    assert "Orchestrator (memory_lookup): memory" in sse_mem
    assert "Neovim" in sse_mem
    assert "timeline_retrieval" not in sse_mem
    assert "knowledge_graph" not in sse_mem
    assert "plan_action" not in sse_mem

    # 2. Timeline query invokes Timeline Agent with active + superseded chronological records
    tl_turn = await client.post(
        "/api/v1/chat",
        headers=owner_headers,
        json={
            "message": "What changed in our database choices over time?",
            "conversation_id": mem_turn.json()["conversation_id"],
        },
    )
    tl_run_id = tl_turn.json()["run_id"]
    async with client.stream(
        "GET", f"/api/v1/chat/stream/{tl_run_id}", headers=owner_headers
    ) as s_tl:
        sse_tl = (await s_tl.aread()).decode("utf-8")
    assert "timeline_retrieval" in sse_tl
    assert "Chronological Timeline" in _join_sse_tokens(sse_tl)
    assert "superseded" in _join_sse_tokens(sse_tl)

    # 3. Graph query invokes Graph Discovery without planning/timeline
    gr_turn = await client.post(
        "/api/v1/chat",
        headers=owner_headers,
        json={
            "message": "Show related projects and dependencies across my stack",
            "conversation_id": mem_turn.json()["conversation_id"],
        },
    )
    async with client.stream(
        "GET", f"/api/v1/chat/stream/{gr_turn.json()['run_id']}", headers=owner_headers
    ) as s_gr:
        sse_gr = (await s_gr.aread()).decode("utf-8")
    assert "knowledge_graph" in sse_gr
    assert "Related Workspace Graph" in _join_sse_tokens(sse_gr)

    # 4. Action request pauses via LangGraph interrupt(), persists checkpoint + pending action
    act_turn = await client.post(
        "/api/v1/chat",
        headers=owner_headers,
        json={"message": "Create a task to implement API key rotation urgent"},
    )
    assert act_turn.status_code == 201
    act_run_id = act_turn.json()["run_id"]
    async with client.stream(
        "GET", f"/api/v1/chat/stream/{act_run_id}", headers=owner_headers
    ) as s_act:
        sse_act = (await s_act.aread()).decode("utf-8")
    assert "plan_action" in sse_act
    assert "event: interrupt" in sse_act
    assert "awaiting_approval" in sse_act

    session_factory = async_sessionmaker(db_engine, expire_on_commit=False)
    async with session_factory() as db:
        run_row = await db.scalar(select(ChatRun).where(ChatRun.id == UUID(act_run_id)))
        assert run_row is not None
        assert run_row.intent == "action_request"
        assert run_row.execution_plan_json == ["memory", "research", "planning"]
        assert run_row.status == "awaiting_approval"

        ckpts = (
            await db.scalars(select(AgentCheckpoint).where(AgentCheckpoint.thread_id == act_run_id))
        ).all()
        assert len(ckpts) >= 1

    actions_res = await client.get("/api/v1/actions", headers=owner_headers)
    assert actions_res.status_code == 200
    assert actions_res.json()["total"] == 1
    action_id = actions_res.json()["items"][0]["id"]
    assert actions_res.json()["items"][0]["status"] == "pending"
    assert actions_res.json()["items"][0]["action_type"] == "create_task"

    # Cross-user isolation on actions & tasks
    assert (await client.get("/api/v1/actions", headers=other_headers)).json()["total"] == 0
    forbidden_approve = await client.post(
        f"/api/v1/actions/{action_id}/approve",
        headers=other_headers,
        json={"note": "unauthorized"},
    )
    assert forbidden_approve.status_code == 404

    # 5. Approve action -> resumes LangGraph checkpoint -> creates TaskItem -> completes run
    approved = await client.post(
        f"/api/v1/actions/{action_id}/approve",
        headers=owner_headers,
        json={"note": "Approved for Sprint 4"},
    )
    assert approved.status_code == 200
    approved_body = approved.json()
    assert approved_body["action"]["status"] == "executed"
    assert approved_body["action"]["decision_note"] == "Approved for Sprint 4"
    assert approved_body["resumed_run_status"] == "completed"
    assert approved_body["created_task"]["priority"] == "high"
    assert approved_body["created_task"]["status"] == "todo"
    created_task_id = approved_body["created_task"]["id"]

    # Double decision blocked cleanly
    dup_approve = await client.post(
        f"/api/v1/actions/{action_id}/approve",
        headers=owner_headers,
    )
    assert dup_approve.status_code == 409

    # Task lifecycle: update -> verify -> delete
    upd_task = await client.patch(
        f"/api/v1/tasks/{created_task_id}",
        headers=owner_headers,
        json={"status": "done"},
    )
    assert upd_task.status_code == 200
    assert upd_task.json()["status"] == "done"

    tasks_list = await client.get("/api/v1/tasks", headers=owner_headers)
    assert tasks_list.json()["total"] == 1
    assert (await client.get("/api/v1/tasks", headers=other_headers)).json()["total"] == 0

    del_task = await client.delete(f"/api/v1/tasks/{created_task_id}", headers=owner_headers)
    assert del_task.status_code == 204
    assert (await client.get("/api/v1/tasks", headers=owner_headers)).json()["total"] == 0

    # 6. Prepare-tier draft rejection resumes checkpoint without creating tasks
    gh_turn = await client.post(
        "/api/v1/chat",
        headers=owner_headers,
        json={"message": "Draft a GitHub issue for fixing Qdrant batching"},
    )
    gh_run_id = gh_turn.json()["run_id"]
    async with client.stream(
        "GET", f"/api/v1/chat/stream/{gh_run_id}", headers=owner_headers
    ) as s_gh:
        await s_gh.aread()

    pending_actions = (
        await client.get("/api/v1/actions", params={"status": "pending"}, headers=owner_headers)
    ).json()
    assert pending_actions["total"] == 1
    gh_action_id = pending_actions["items"][0]["id"]
    assert pending_actions["items"][0]["permission_tier"] == "prepare"

    rejected = await client.post(
        f"/api/v1/actions/{gh_action_id}/reject",
        headers=owner_headers,
        json={"note": "Not needed yet"},
    )
    assert rejected.status_code == 200
    assert rejected.json()["action"]["status"] == "rejected"
    assert rejected.json()["resumed_run_status"] == "completed"

    async with session_factory() as db:
        final_run = await db.scalar(select(ChatRun).where(ChatRun.id == UUID(act_run_id)))
        assert final_run is not None
        assert final_run.status == "completed"
        actions_in_db = (await db.scalars(select(ProposedAction))).all()
        assert len(actions_in_db) == 2
        tasks_in_db = (await db.scalars(select(TaskItem))).all()
        assert len(tasks_in_db) == 0
        audit_actions = set((await db.scalars(select(AuditLog.action))).all())
        assert {
            "action.proposed",
            "action.approved",
            "action.executed",
            "action.rejected",
            "task.update",
            "task.delete",
        }.issubset(audit_actions)
