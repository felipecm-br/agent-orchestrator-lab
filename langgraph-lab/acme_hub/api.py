"""Inbound Adapter HTTP (FastAPI) — Async REST, SSE Token-a-Token, Debugger Steps, HITL & CORS.

Suporta:
  - `ACME_AUTH_MODE=jwt` (Produção): valida `Authorization: Bearer <JWT>` via Cognito JWKS/HS256;
  - `ACME_AUTH_MODE=dev_headers` (Dev/Local): lê headers `X-Tenant-Id`, `X-User-Id`, `X-User-Roles`;
  - `POST /v1/chat/stream`: emite eventos SSE (`step` com arquivo/função -> `delta` token-a-token
    -> `hitl` ou `answer` -> `done`) prontos para o Debugger interativo no front/web.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from langchain_core.messages import HumanMessage
from langgraph.errors import GraphRecursionError
from langgraph.types import Command
from pydantic import BaseModel, Field

from acme_hub.auth import AuthVerificationError
from acme_hub.config import Settings
from acme_hub.factory import RuntimeBundle, build_runtime
from acme_hub.graph import make_config
from acme_hub.models import AuthContext
from acme_hub.ports import TraceEvent
from acme_hub.telemetry import extract_or_create_trace_id

NODE_FILE_MAP: dict[str, tuple[str, str]] = {
    "guardrail_input": ("acme_hub/adapters/{mode}.py", "evaluate_input()"),
    "policy_gate": ("acme_hub/security.py", "evaluate_policy()"),
    "router": ("acme_hub/graph.py", "router_node()"),
    "docs_rag": ("acme_hub/retrieval.py", "HybridRetriever.search() + synthesize_rag()"),
    "tickets": ("acme_hub/domain.py", "get_ticket_scoped()"),
    "billing_refund": ("acme_hub/graph.py", "billing_refund_hitl_node() -> interrupt()"),
    "general": ("acme_hub/memory.py", "trim_messages_safely() + synthesize_general()"),
    "blocked": ("acme_hub/graph.py", "blocked_node()"),
}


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
        "route": result.get("route", "unknown"),
        "response": reply,
        "retrieved_docs": result.get("retrieved_docs", []),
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


def _format_recursion_fallback(auth: AuthContext, mode: str, trace_id: str) -> dict[str, Any]:
    return {
        "status": "fallback",
        "mode": mode,
        "trace_id": trace_id,
        "thread_id": auth.thread_id,
        "route": "fallback",
        "response": (
            "Não consegui concluir sua solicitação dentro do limite seguro de etapas. "
            "Tente reformular a pergunta ou acione o atendimento humano."
        ),
        "retrieved_docs": [],
        "blocked_reason": "recursion_limit_exceeded",
        "audit_trail": ["graph:recursion_limit_exceeded"],
    }


def _sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def create_app(runtime: RuntimeBundle | None = None) -> FastAPI:
    bundle = runtime or build_runtime(Settings.from_env())
    app = FastAPI(
        title="Acme Hub Orchestrator API",
        version="0.4.0",
        description="Orquestrador Multiagente LangGraph (Async SSE, RAG Híbrido, Guardrails, JWT).",
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "https://felipecm-br.github.io",
            "http://localhost:5173",
            "http://127.0.0.1:5173",
            "http://localhost:4173",
            "*",
        ],
        allow_credentials=False,
        allow_private_network=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Trace-Id"],
    )

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/readyz")
    async def readyz() -> dict[str, str]:
        return {
            "status": "ready",
            "mode": bundle.settings.mode,
            "auth_mode": bundle.settings.auth_mode,
            "model": bundle.settings.bedrock_model_id
            if bundle.settings.mode == "aws"
            else "local-deterministic",
        }

    @app.post("/v1/chat")
    async def chat(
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
        try:
            result = await asyncio.to_thread(
                bundle.orchestrator.invoke,
                {
                    "messages": [HumanMessage(content=payload.prompt)],
                    "auth": auth.model_dump(),
                    "audit_trail": [],
                },
                make_config(auth),
            )
            formatted = _format_graph_result(auth, bundle.settings.mode, trace_id, result)
        except GraphRecursionError:
            result = {"route": "fallback", "blocked_reason": "recursion_limit_exceeded"}
            formatted = _format_recursion_fallback(auth, bundle.settings.mode, trace_id)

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
    async def resume_hitl(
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
        result = await asyncio.to_thread(
            bundle.orchestrator.invoke,
            Command(resume={"approved": payload.approved}),
            make_config(auth),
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
    async def chat_stream(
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

        async def event_generator() -> AsyncIterator[str]:
            yield _sse(
                "step",
                {
                    "node": "api_gateway",
                    "file": "acme_hub/api.py",
                    "fn": "_resolve_auth() + extract_or_create_trace_id()",
                    "status": "ok",
                    "detail": f"tenant={auth.tenant_id}, roles={auth.roles}, trace={trace_id[:8]}",
                },
            )

            # Executa o grafo em stream de atualizações de nós para o debugger ver cada passo real
            def _collect_updates() -> tuple[list[tuple[str, dict[str, Any]]], dict[str, Any]]:
                updates: list[tuple[str, dict[str, Any]]] = []
                merged: dict[str, Any] = {}
                for chunk in bundle.orchestrator.stream(
                    {
                        "messages": [HumanMessage(content=payload.prompt)],
                        "auth": auth.model_dump(),
                        "audit_trail": [],
                    },
                    config=make_config(auth),
                    stream_mode="updates",
                ):
                    for node_name, delta in chunk.items():
                        updates.append((node_name, delta if isinstance(delta, dict) else {}))
                        if isinstance(delta, dict):
                            merged.update(delta)
                        elif node_name == "__interrupt__":
                            merged["__interrupt__"] = delta
                return updates, merged

            mode_label = bundle.settings.mode
            try:
                updates, merged = await asyncio.to_thread(_collect_updates)
            except GraphRecursionError:
                merged = {"route": "fallback", "blocked_reason": "recursion_limit_exceeded"}
                formatted = _format_recursion_fallback(auth, mode_label, trace_id)
                yield _sse(
                    "step",
                    {
                        "node": "blocked",
                        "file": "acme_hub/api.py",
                        "fn": "except GraphRecursionError -> fallback",
                        "status": "blocked",
                        "detail": "recursion_limit_exceeded -> fallback seguro (sem HTTP 500)",
                    },
                )
                for chunk_text in bundle.synthesizer.stream_text(text=formatted["response"]):
                    yield _sse("delta", {"text": chunk_text})
                    await asyncio.sleep(0)
                yield _sse("answer", formatted)
                _emit_telemetry(
                    bundle,
                    trace_id=trace_id,
                    auth=auth,
                    result=merged,
                    status="fallback",
                    started_at=started_at,
                )
                yield _sse("done", {"trace_id": trace_id})
                return

            for node_name, delta in updates:
                if node_name == "__interrupt__":
                    continue
                file_tpl, fn_name = NODE_FILE_MAP.get(
                    node_name, ("acme_hub/graph.py", f"{node_name}()")
                )
                step_status = "blocked" if delta.get("blocked_reason") else "ok"
                trail = delta.get("audit_trail") or []
                detail = trail[-1] if trail else f"node={node_name}"
                yield _sse(
                    "step",
                    {
                        "node": node_name,
                        "file": file_tpl.format(mode=mode_label),
                        "fn": fn_name,
                        "status": step_status,
                        "detail": str(detail),
                    },
                )

            formatted = _format_graph_result(auth, mode_label, trace_id, merged)

            if formatted["status"] == "hitl_required":
                yield _sse("hitl", formatted)
            else:
                # Streaming token-a-token via SynthesizerPort (converse_stream na AWS / local)
                reply_text = formatted.get("response", "")
                for chunk_text in bundle.synthesizer.stream_text(text=reply_text):
                    yield _sse("delta", {"text": chunk_text})
                    await asyncio.sleep(0)
                yield _sse("answer", formatted)

            _emit_telemetry(
                bundle,
                trace_id=trace_id,
                auth=auth,
                result=merged,
                status=formatted["status"],
                started_at=started_at,
            )
            yield _sse(
                "step",
                {
                    "node": "telemetry",
                    "file": "acme_hub/telemetry.py",
                    "fn": "AsyncTelemetryExporter.record()",
                    "status": "ok",
                    "detail": f"queued async (0ms block) · trace={trace_id[:8]}",
                },
            )
            yield _sse("done", {"trace_id": trace_id})

        return StreamingResponse(
            event_generator(),
            media_type="text/event-stream",
            headers={"X-Trace-Id": trace_id},
        )

    return app


app = create_app()
