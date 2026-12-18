"""Testes do Inbound Adapter HTTP (FastAPI): healthz, readyz, auth, HITL e SSE."""

from __future__ import annotations

from fastapi.testclient import TestClient
from langgraph.errors import GraphRecursionError

from acme_hub import Settings, build_runtime
from acme_hub.api import create_app
from acme_hub.telemetry import AsyncTelemetryExporter


def _make_client() -> TestClient:
    runtime = build_runtime(Settings(mode="local"))
    return TestClient(create_app(runtime))


def test_health_and_readiness_endpoints():
    client = _make_client()
    assert client.get("/healthz").json() == {"status": "ok"}

    ready = client.get("/readyz").json()
    assert ready["status"] == "ready"
    assert ready["mode"] == "local"


def test_chat_requires_identity_headers_and_supports_hitl_resume():
    client = _make_client()

    # Sem headers autenticados de gateway/JWT -> 401
    unauth = client.post("/v1/chat", json={"session_id": "s1", "prompt": "oi"})
    assert unauth.status_code == 401

    headers = {
        "X-Tenant-Id": "org-alpha",
        "X-User-Id": "user-carol",
        "X-User-Roles": "admin",
    }

    # 1. Dispara HITL via /v1/chat
    paused = client.post(
        "/v1/chat",
        headers=headers,
        json={"session_id": "sess-api-hitl", "prompt": "Quero aprovar reembolso de R$ 700"},
    )
    assert paused.status_code == 200
    body = paused.json()
    assert body["status"] == "hitl_required"
    assert body["interrupt"]["action"]["tool"] == "approve_refund"

    # 2. Retoma via /v1/chat/resume
    resumed = client.post(
        "/v1/chat/resume",
        headers=headers,
        json={"session_id": "sess-api-hitl", "approved": True},
    )
    assert resumed.status_code == 200
    resumed_body = resumed.json()
    assert resumed_body["status"] == "completed"
    assert "Reembolso aprovado e executado" in resumed_body["response"]


def test_chat_stream_emits_sse_steps_deltas_and_done():
    client = _make_client()
    headers = {
        "X-Tenant-Id": "org-alpha",
        "X-User-Id": "user-op",
        "X-User-Roles": "operator",
    }

    resp = client.post(
        "/v1/chat/stream",
        headers=headers,
        json={"session_id": "sess-sse", "prompt": "Qual o status do ticket TKT-402?"},
    )
    assert resp.status_code == 200
    assert "text/event-stream" in resp.headers["content-type"]
    assert "event: step" in resp.text
    assert "security.py" in resp.text
    assert "domain.py" in resp.text
    assert "event: delta" in resp.text
    assert "event: answer" in resp.text
    assert "TKT-402" in resp.text
    assert "event: done" in resp.text


def test_chat_stream_emits_hitl_event_on_interrupt():
    client = _make_client()
    headers = {
        "X-Tenant-Id": "org-alpha",
        "X-User-Id": "user-carol",
        "X-User-Roles": "admin",
    }

    resp = client.post(
        "/v1/chat/stream",
        headers=headers,
        json={"session_id": "sess-sse-hitl", "prompt": "Quero aprovar reembolso de R$ 750"},
    )
    assert resp.status_code == 200
    assert "event: hitl" in resp.text
    assert "approve_refund" in resp.text


def test_cors_allows_private_network_preflight_for_github_pages_debugger():
    client = _make_client()
    resp = client.options(
        "/v1/chat/stream",
        headers={
            "Origin": "https://felipecm-br.github.io",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type,x-tenant-id,x-user-id,x-user-roles",
            "Access-Control-Request-Private-Network": "true",
        },
    )
    assert resp.status_code == 200
    assert resp.headers.get("access-control-allow-private-network") == "true"


def test_recursion_limit_error_returns_safe_fallback_and_emits_telemetry():
    captured = []
    telemetry = AsyncTelemetryExporter(sink=captured.append)
    runtime = build_runtime(Settings(mode="local"), telemetry=telemetry)

    class LoopingOrchestrator:
        def invoke(self, *_args, **_kwargs):
            raise GraphRecursionError("Recursion limit of 10 reached")

        def stream(self, *_args, **_kwargs):
            raise GraphRecursionError("Recursion limit of 10 reached")

    runtime.orchestrator = LoopingOrchestrator()
    client = TestClient(create_app(runtime))
    headers = {
        "X-Tenant-Id": "org-alpha",
        "X-User-Id": "user-bob",
        "X-User-Roles": "member",
    }

    resp = client.post(
        "/v1/chat",
        headers=headers,
        json={"session_id": "sess-loop", "prompt": "loop infinito"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "fallback"
    assert body["blocked_reason"] == "recursion_limit_exceeded"

    stream_resp = client.post(
        "/v1/chat/stream",
        headers=headers,
        json={"session_id": "sess-loop", "prompt": "loop infinito"},
    )
    assert stream_resp.status_code == 200
    assert "recursion_limit_exceeded" in stream_resp.text
    assert "event: done" in stream_resp.text

    telemetry.flush(timeout=1.0)
    telemetry.close()
    assert len(captured) == 2
    assert all(ev["status"] == "fallback" for ev in captured)
