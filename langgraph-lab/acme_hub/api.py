"""Inbound Adapter HTTP (FastAPI) — REST, SSE, HITL, JWT Verifier & W3C traceparent.

Suporta dois modos de autenticação:
  - `ACME_AUTH_MODE=jwt` (Produção): valida `Authorization: Bearer <JWT>` via Cognito JWKS/HS256;
  - `ACME_AUTH_MODE=dev_headers` (Dev/Local): lê headers `X-Tenant-Id`, `X-User-Id`, `X-User-Roles`.
"""

from __future__ import annotations

import json
import time
from collections.abc import Iterator
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Response
from fastapi.responses import StreamingResponse
from langchain_core.messages import HumanMessage
from langgraph.types import Command
from pydantic import BaseModel, Field

from acme_hub.auth import AuthVerificationError
from acme_hub.config import Settings
from acme_hub.factory import RuntimeBundle, build_runtime
from acme_hub.graph import make_config
from acme_hub.models import AuthContext
from acme_hub.ports import TraceEvent
from acme_hub.telemetry import extract_or_create_trace_id


class ChatRequest(BaseModel):
    session_id: str = Field(min_length=1)
    prompt: str = Field(min_length=1)


class ResumeRequest(BaseModel):
    session_id: str = Field(min_length=1)
    approved: bool


def _resolve_auth(
    *,
    bundle: RuntimeBundle,
    session_id: str,
    authorization: str | None,
    x_tenant_id: str | None,
    x_user_id: str | None,
    x_user_roles: str | None,
) -> AuthContext:
    if bundle.settings.auth_mode == "jwt":
        if not authorization or not bundle.auth_verifier:
            raise HTTPException(
                status_code=401,
                detail="Authorization Bearer JWT obrigatório quando ACME_AUTH_MODE=jwt.",
            )
        try:
            return bundle.auth_verifier.verify_bearer(authorization, session_id=session_id)
        except AuthVerificationError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc

    if not x_tenant_id or not x_user_id:
        raise HTTPException(
            status_code=401,
            detail="Headers de identidade autenticada (X-Tenant-Id, X-User-Id) são obrigatórios.",
        )
    roles = [r.strip() for r in (x_user_roles or "").split(",") if r.strip()]
    return AuthContext(
        tenant_id=x_tenant_id,
        user_id=x_user_id,
        session_id=session_id,
        roles=roles,
    )


def _format_graph_result(
    auth: AuthContext, mode: str, trace_id: str, result: dict[str, Any]
) -> dict[str, Any]:
    if "__interrupt__" in result and result["__interrupt__"]:
        return {
            "status": "hitl_required",
            "mode": mode,
            "trace_id": trace_id,
            "thread_id": auth.thread_id,
            "interrupt": result["__interrupt__"][0].value,
            "audit_trail": result.get("audit_trail", []),
        }
    messages = result.get("messages", [])
    reply = str(messages[-1].content) if messages else ""
    return {
        "status": "completed",
        "mode": mode,
        "trace_id": trace_id,
        "thread_id": auth.thread_id,
        "response": reply,
        "blocked_reason": result.get("blocked_reason"),
        "audit_trail": result.get("audit_trail", []),
    }


def _emit_telemetry(
    bundle: RuntimeBundle,
    *,
    trace_id: str,
    auth: AuthContext,
    result: dict[str, Any],
    status: str,
    started_at: float,
) -> None:
    latency_ms = round((time.perf_counter() - started_at) * 1000.0, 2)
    bundle.telemetry.record(
        TraceEvent(
            trace_id=trace_id,
            session_id=auth.session_id,
            tenant_id=auth.tenant_id,
            route=str(result.get("route", "unknown")),
            latency_ms=latency_ms,
            status=status,
            mode=bundle.settings.mode,
            metadata={"blocked_reason": result.get("blocked_reason")},
        )
    )


def create_app(runtime: RuntimeBundle | None = None) -> FastAPI:
    bundle = runtime or build_runtime(Settings.from_env())
    app = FastAPI(
        title="Acme Hub Orchestrator API",
        version="0.3.0",
        description="Orquestrador Multiagente LangGraph (RAG Híbrido, Guardrails, JWT, OTel/SSE).",
    )

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        # Liveness puro: NUNCA checar dependências externas (evita restart em cascata no ECS)
        return {"status": "ok"}

    @app.get("/readyz")
    def readyz() -> dict[str, str]:
        return {
            "status": "ready",
            "mode": bundle.settings.mode,
            "auth_mode": bundle.settings.auth_mode,
            "model": bundle.settings.bedrock_model_id
            if bundle.settings.mode == "aws"
            else "local-deterministic",
        }

    @app.post("/v1/chat")
    def chat(
        payload: ChatRequest,
        response: Response,
        authorization: str | None = Header(default=None),
        traceparent: str | None = Header(default=None),
        x_tenant_id: str | None = Header(default=None),
        x_user_id: str | None = Header(default=None),
        x_user_roles: str | None = Header(default=None),
    ) -> dict[str, Any]:
        started_at = time.perf_counter()
        trace_id = extract_or_create_trace_id(traceparent)
        response.headers["X-Trace-Id"] = trace_id

        auth = _resolve_auth(
            bundle=bundle,
            session_id=payload.session_id,
            authorization=authorization,
            x_tenant_id=x_tenant_id,
            x_user_id=x_user_id,
            x_user_roles=x_user_roles,
        )
        result = bundle.orchestrator.invoke(
            {
                "messages": [HumanMessage(content=payload.prompt)],
                "auth": auth.model_dump(),
                "audit_trail": [],
            },
            config=make_config(auth),
        )
        formatted = _format_graph_result(auth, bundle.settings.mode, trace_id, result)
        _emit_telemetry(
            bundle,
            trace_id=trace_id,
            auth=auth,
            result=result,
            status=formatted["status"],
            started_at=started_at,
        )
        return formatted

    @app.post("/v1/chat/resume")
    def resume_hitl(
        payload: ResumeRequest,
        response: Response,
        authorization: str | None = Header(default=None),
        traceparent: str | None = Header(default=None),
        x_tenant_id: str | None = Header(default=None),
        x_user_id: str | None = Header(default=None),
        x_user_roles: str | None = Header(default=None),
    ) -> dict[str, Any]:
        started_at = time.perf_counter()
        trace_id = extract_or_create_trace_id(traceparent)
        response.headers["X-Trace-Id"] = trace_id

        auth = _resolve_auth(
            bundle=bundle,
            session_id=payload.session_id,
            authorization=authorization,
            x_tenant_id=x_tenant_id,
            x_user_id=x_user_id,
            x_user_roles=x_user_roles,
        )
        result = bundle.orchestrator.invoke(
            Command(resume={"approved": payload.approved}),
            config=make_config(auth),
        )
        formatted = _format_graph_result(auth, bundle.settings.mode, trace_id, result)
        _emit_telemetry(
            bundle,
            trace_id=trace_id,
            auth=auth,
            result=result,
            status=formatted["status"],
            started_at=started_at,
        )
        return formatted

    @app.post("/v1/chat/stream")
    def chat_stream(
        payload: ChatRequest,
        authorization: str | None = Header(default=None),
        traceparent: str | None = Header(default=None),
        x_tenant_id: str | None = Header(default=None),
        x_user_id: str | None = Header(default=None),
        x_user_roles: str | None = Header(default=None),
    ) -> StreamingResponse:
        started_at = time.perf_counter()
        trace_id = extract_or_create_trace_id(traceparent)
        auth = _resolve_auth(
            bundle=bundle,
            session_id=payload.session_id,
            authorization=authorization,
            x_tenant_id=x_tenant_id,
            x_user_id=x_user_id,
            x_user_roles=x_user_roles,
        )

        def event_generator() -> Iterator[str]:
            status_payload = json.dumps({"step": "processing", "trace_id": trace_id})
            yield f"event: status\ndata: {status_payload}\n\n"
            result = bundle.orchestrator.invoke(
                {
                    "messages": [HumanMessage(content=payload.prompt)],
                    "auth": auth.model_dump(),
                    "audit_trail": [],
                },
                config=make_config(auth),
            )
            formatted = _format_graph_result(auth, bundle.settings.mode, trace_id, result)
            _emit_telemetry(
                bundle,
                trace_id=trace_id,
                auth=auth,
                result=result,
                status=formatted["status"],
                started_at=started_at,
            )
            yield f"event: answer\ndata: {json.dumps(formatted, ensure_ascii=False)}\n\n"
            yield "event: done\ndata: {}\n\n"

        return StreamingResponse(
            event_generator(),
            media_type="text/event-stream",
            headers={"X-Trace-Id": trace_id},
        )

    return app


app = create_app()
