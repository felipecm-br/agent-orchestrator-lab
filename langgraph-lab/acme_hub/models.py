"""Contratos de identidade (JWT), decisão de autorização e estado do grafo."""

from __future__ import annotations

from typing import Annotated, Any, Literal, TypedDict

from langchain_core.messages import AnyMessage
from langgraph.graph.message import add_messages
from pydantic import BaseModel, Field

RouteName = Literal["docs_rag", "tickets", "billing_refund", "general", "blocked"]


class AuthContext(BaseModel):
    """Identidade extraída do JWT (NUNCA confiar em tenant_id/role/session_id do body)."""

    tenant_id: str
    user_id: str
    session_id: str
    roles: list[str] = Field(default_factory=list)

    @property
    def thread_id(self) -> str:
        """Chave composta de isolamento no Checkpointer (evita IDOR)."""
        return f"TENANT#{self.tenant_id}#USER#{self.user_id}#SESSION#{self.session_id}"


class PolicyDecision(BaseModel):
    """Decisão retornada pelo Policy Gate (compatível com evolução futura para OPA/Rego)."""

    allow: bool = False
    reason: str = "default_deny"
    allowed_domains: list[str] = Field(default_factory=list)
    can_approve_refund: bool = False


class AgentState(TypedDict):
    """Estado explícito e tipado trafegado entre os nós do LangGraph."""

    messages: Annotated[list[AnyMessage], add_messages]
    auth: dict[str, Any]
    sanitized_input: str
    pii_redacted: bool
    blocked_reason: str | None
    policy: dict[str, Any]
    route: RouteName
    retrieved_docs: list[dict[str, Any]]
    pending_action: dict[str, Any] | None
    audit_trail: list[str]
