"""Inbound Adapter HTTP (FastAPI) — REST, Streaming SSE e Retomada HITL.

Pronto para rodar local (`ACME_MODE=local`) ou em container Docker na AWS
(ECS Fargate / App Runner com `ACME_MODE=aws`).

Nota de segurança:
  Em produção atrás do API Gateway / ALB com Cognito JWT Authorizer, as claims
  validadas chegam via headers confiáveis injetados pela borda (nunca do JSON body).
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import StreamingResponse
from langchain_core.messages import HumanMessage
from langgraph.types import Command
from pydantic import BaseModel, Field

from acme_hub.config import Settings
from acme_hub.factory import RuntimeBundle, build_runtime
from acme_hub.graph import make_config
from acme_hub.models import AuthContext


class ChatRequest(BaseModel):
    session_id: str = Field(min_length=1)
    prompt: str = Field(min_length=1)


class ResumeRequest(BaseModel):
    session_id: str = Field(min_length=1)
    approved: bool


def _extract_auth(
    *,
    session_id: str,
    x_tenant_id: str | None,
    x_user_id: str | None,
    x_user_roles: str | None,
) -> AuthContext:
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


def _format_graph_result(auth: AuthContext, mode: str, result: dict[str, Any]) -> dict[str, Any]:
    if "__interrupt__" in result and result["__interrupt__"]:
        return {
            "status": "hitl_required",
            "mode": mode,
            "thread_id": auth.thread_id,
            "interrupt": result["__interrupt__"][0].value,
            "audit_trail": result.get("audit_trail", []),
        }
    messages = result.get("messages", [])
    reply = str(messages[-1].content) if messages else ""
    return {
        "status": "completed",
        "mode": mode,
        "thread_id": auth.thread_id,
        "response": reply,
        "blocked_reason": result.get("blocked_reason"),
        "audit_trail": result.get("audit_trail", []),
    }


def create_app(runtime: RuntimeBundle | None = None) -> FastAPI:
    bundle = runtime or build_runtime(Settings.from_env())
    app = FastAPI(
        title="Acme Hub Orchestrator API",
        version="0.2.0",
        description="Orquestrador Multiagente LangGraph com modo Local e AWS (Bedrock + DynamoDB).",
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
            "model": bundle.settings.bedrock_model_id
            if bundle.settings.mode == "aws"
            else "local-deterministic",
        }

    @app.post("/v1/chat")
    def chat(
        payload: ChatRequest,
        x_tenant_id: str | None = Header(default=None),
        x_user_id: str | None = Header(default=None),
        x_user_roles: str | None = Header(default=None),
    ) -> dict[str, Any]:
        auth = _extract_auth(
            session_id=payload.session_id,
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
        return _format_graph_result(auth, bundle.settings.mode, result)

    @app.post("/v1/chat/resume")
    def resume_hitl(
        payload: ResumeRequest,
        x_tenant_id: str | None = Header(default=None),
        x_user_id: str | None = Header(default=None),
        x_user_roles: str | None = Header(default=None),
    ) -> dict[str, Any]:
        auth = _extract_auth(
            session_id=payload.session_id,
            x_tenant_id=x_tenant_id,
            x_user_id=x_user_id,
            x_user_roles=x_user_roles,
        )
        result = bundle.orchestrator.invoke(
            Command(resume={"approved": payload.approved}),
            config=make_config(auth),
        )
        return _format_graph_result(auth, bundle.settings.mode, result)

    @app.post("/v1/chat/stream")
    def chat_stream(
        payload: ChatRequest,
        x_tenant_id: str | None = Header(default=None),
        x_user_id: str | None = Header(default=None),
        x_user_roles: str | None = Header(default=None),
    ) -> StreamingResponse:
        auth = _extract_auth(
            session_id=payload.session_id,
            x_tenant_id=x_tenant_id,
            x_user_id=x_user_id,
            x_user_roles=x_user_roles,
        )

        def event_generator() -> Iterator[str]:
            yield f"event: status\ndata: {json.dumps({'step': 'processing'})}\n\n"
            result = bundle.orchestrator.invoke(
                {
                    "messages": [HumanMessage(content=payload.prompt)],
                    "auth": auth.model_dump(),
                    "audit_trail": [],
                },
                config=make_config(auth),
            )
            formatted = _format_graph_result(auth, bundle.settings.mode, result)
            yield f"event: answer\ndata: {json.dumps(formatted, ensure_ascii=False)}\n\n"
            yield "event: done\ndata: {}\n\n"

        return StreamingResponse(event_generator(), media_type="text/event-stream")

    return app


app = create_app()
