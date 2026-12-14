#!/usr/bin/env bash
set -euo pipefail

API_URL="${API_URL:-http://127.0.0.1:8000}"
WEB_URL="${WEB_URL:-http://127.0.0.1:3000}"

echo "Checking API liveness and readiness at ${API_URL}..."
curl -sf "${API_URL}/health/live" >/dev/null
curl -sf "${API_URL}/health/ready" >/dev/null

echo "Checking Web login page at ${WEB_URL}..."
curl -sf "${WEB_URL}/login" >/dev/null

echo "Running end-to-end containerized API smoke workflow..."
API_URL="${API_URL}" python3 - <<'PY'
import json
import os
import time
import urllib.error
import urllib.request
import uuid

api = os.environ["API_URL"].rstrip("/")
email = f"smoke-{int(time.time())}-{uuid.uuid4().hex[:6]}@example.com"
password = "SmokeTestPassword!123"


def request_json(method: str, path: str, body: dict | None = None, token: str | None = None) -> tuple[int, dict]:
    headers = {}
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(f"{api}{path}", data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=15) as resp:
        raw = resp.read().decode("utf-8")
        return resp.status, json.loads(raw) if raw else {}


status, user = request_json("POST", "/api/v1/auth/register", {"email": email, "password": password})
assert status == 201, status

status, login = request_json("POST", "/api/v1/auth/login", {"email": email, "password": password})
assert status == 200, status
token = login["access_token"]

status, me = request_json("GET", "/api/v1/auth/me", token=token)
assert status == 200 and me["email"] == email

status, proj = request_json("POST", "/api/v1/projects", {"name": f"Smoke {uuid.uuid4().hex[:6]}"}, token=token)
assert status == 201, status
project_id = proj["id"]

# Multipart upload using stdlib
boundary = f"----SmokeBoundary{uuid.uuid4().hex}"
file_bytes = b"# Smoke Doc\nContainer smoke check passed.\n"
multipart_body = (
    f"--{boundary}\r\n"
    f'Content-Disposition: form-data; name="project_id"\r\n\r\n{project_id}\r\n'
    f"--{boundary}\r\n"
    f'Content-Disposition: form-data; name="file"; filename="smoke_note.md"\r\n'
    f"Content-Type: text/markdown\r\n\r\n"
).encode("utf-8") + file_bytes + f"\r\n--{boundary}--\r\n".encode("utf-8")

upload_req = urllib.request.Request(
    f"{api}/api/v1/documents/upload",
    data=multipart_body,
    headers={
        "Authorization": f"Bearer {token}",
        "Content-Type": f"multipart/form-data; boundary={boundary}",
    },
    method="POST",
)
with urllib.request.urlopen(upload_req, timeout=15) as resp:
    assert resp.status == 201
    doc = json.loads(resp.read().decode("utf-8"))
doc_id = doc["id"]

# Chat turn + SSE stream verification
status, chat_start = request_json(
    "POST",
    "/api/v1/chat",
    {"message": "Check smoke_note status", "project_id": project_id},
    token=token,
)
assert status == 201, status
run_id = chat_start["run_id"]
conv_id = chat_start["conversation_id"]

sse_req = urllib.request.Request(
    f"{api}/api/v1/chat/stream/{run_id}",
    headers={"Authorization": f"Bearer {token}", "Accept": "text/event-stream"},
    method="GET",
)
with urllib.request.urlopen(sse_req, timeout=20) as resp:
    assert resp.status == 200
    sse_payload = resp.read().decode("utf-8")
assert "event: done" in sse_payload, sse_payload
assert "smoke_note.md" in sse_payload, sse_payload

# Cleanup test artifacts + logout
request_json("DELETE", f"/api/v1/conversations/{conv_id}", token=token)
request_json("DELETE", f"/api/v1/documents/{doc_id}", token=token)
request_json("DELETE", f"/api/v1/projects/{project_id}", token=token)
request_json("POST", "/api/v1/auth/logout", token=token)
print("Container smoke checks passed!")
PY
