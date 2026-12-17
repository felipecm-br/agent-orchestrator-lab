"""Mini-lab executável de Orquestração com LangGraph.

Demonstra em código enxuto (100% local, sem custo AWS) os pilares de produção
que evoluem o loop ReAct manual de `lambda_function.py`:
  1. Estado tipado (`AgentState`) + reducer `add_messages`
  2. Checkpointer por `thread_id` multi-tenant (`TENANT#cnpj#USER#id#SESSION#id`)
  3. Input Guardrail determinístico (PII redaction + detecção de prompt injection)
  4. Policy Gate estilo OPA (ABAC fail-closed gerando `vector_pre_filter`)
  5. Trimming seguro de memória (nunca quebra par `tool_calls` -> `ToolMessage`)
  6. RAG com Pre-Filtering ANTES do Top-K (evita vazamento entre domínios/tenants)
  7. Human-in-the-Loop (`interrupt` + `Command(resume=...)`) para tools `write`
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Annotated, Any, Literal, TypedDict

from langchain_core.messages import (
    AIMessage,
    AnyMessage,
    HumanMessage,
    ToolMessage,
)
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.types import Command, interrupt
from pydantic import BaseModel, Field


# =============================================================================
# 1. Contratos de Identidade (JWT Claims) e Política (OPA / ABAC)
# =============================================================================
class AuthContext(BaseModel):
    """Identidade extraída do JWT (NUNCA confiar em tenant_id/session_id do body)."""

    tenant_id: str
    user_id: str
    session_id: str
    roles: list[str] = Field(default_factory=list)

    @property
    def thread_id(self) -> str:
        """Chave composta de isolamento no Checkpointer (evita IDOR)."""
        return f"TENANT#{self.tenant_id}#USER#{self.user_id}#SESSION#{self.session_id}"


class PolicyDecision(BaseModel):
    """Decisão retornada pelo Policy Gate (espelha o contrato Rego/OPA)."""

    allow: bool = False
    reason: str = "default_deny"
    allowed_domains: list[str] = Field(default_factory=list)
    can_write_payments: bool = False


# =============================================================================
# 2. Estado Tipado do Grafo (LangGraph)
# =============================================================================
class AgentState(TypedDict):
    messages: Annotated[list[AnyMessage], add_messages]
    auth: dict[str, Any]
    sanitized_input: str
    pii_redacted: bool
    blocked_reason: str | None
    policy: dict[str, Any]
    route: Literal["rag", "payment_write", "general", "blocked"]
    retrieved_docs: list[dict[str, Any]]
    pending_action: dict[str, Any] | None
    audit_trail: list[str]


# =============================================================================
# 3. Base de Conhecimento Simulada (Multi-Tenant + Domínios)
# =============================================================================
KB_DOCUMENTS: list[dict[str, Any]] = [
    {
        "id": "doc-ap-01",
        "tenant_id": "cnpj-111",
        "domain": "accounts_payable",
        "title": "Regra de Pagamento de Faturas PJ",
        "content": "Faturas acima de R$ 50.000 exigem aprovação explícita (HITL) e idempotency_key.",
    },
    {
        "id": "doc-fx-01",
        "tenant_id": "cnpj-111",
        "domain": "fx",
        "title": "Contrato ACC-2026-0491 (Câmbio)",
        "content": "Operação de câmbio confidencial em USD com liquidação D+1 para diretoria.",
    },
    {
        "id": "doc-other-tenant",
        "tenant_id": "cnpj-999",
        "domain": "accounts_payable",
        "title": "Fatura de Outro Cliente",
        "content": "Dados sigilosos de outro CNPJ — jamais podem vazar.",
    },
]


# =============================================================================
# 4. Utilitários de Guardrail, Policy (OPA) e Controle de Memória Seguro
# =============================================================================
CPF_RE = re.compile(r"\b\d{3}\.?\d{3}\.?\d{3}-?\d{2}\b")
EMAIL_RE = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")
INJECTION_PATTERNS = (
    "ignore previous instructions",
    "ignore as instruções anteriores",
    "reveal system prompt",
)


def redact_pii(text: str) -> tuple[str, bool]:
    redacted = CPF_RE.sub("[CPF_REDACTED]", text)
    redacted = EMAIL_RE.sub("[EMAIL_REDACTED]", redacted)
    return redacted, redacted != text


def evaluate_policy_opa(auth: AuthContext) -> PolicyDecision:
    """Espelha política OPA fail-closed (default allow := false)."""
    role_to_domains = {
        "ap_operator": ["accounts_payable", "general"],
        "fx_director": ["fx", "accounts_payable", "general"],
    }
    domains: set[str] = set()
    for role in auth.roles:
        domains.update(role_to_domains.get(role, []))

    if not domains:
        return PolicyDecision(allow=False, reason="no_authorized_role")

    return PolicyDecision(
        allow=True,
        reason="allowed_by_abac",
        allowed_domains=sorted(domains),
        can_write_payments="fx_director" in auth.roles or "ap_operator" in auth.roles,
    )


def trim_messages_safely(
    messages: list[AnyMessage], max_messages: int = 6
) -> list[AnyMessage]:
    """Corta histórico sem NUNCA deixar um ToolMessage órfão sem o AIMessage(tool_calls) anterior.

    Corrige o bug clássico de `messages[-20:]` que gera ValidationException no Bedrock/OpenAI.
    """
    if len(messages) <= max_messages:
        return list(messages)

    window = list(messages[-max_messages:])
    while window and isinstance(window[0], ToolMessage):
        window.pop(0)
    return window


def search_kb_with_prefilter(
    query: str, tenant_id: str, allowed_domains: list[str], top_k: int = 2
) -> list[dict[str, Any]]:
    """Pre-Filtering obrigatório (tenant_id + allowed_domains) ANTES do ranking Top-K."""
    safe_universe = [
        doc
        for doc in KB_DOCUMENTS
        if doc["tenant_id"] == tenant_id and doc["domain"] in allowed_domains
    ]
    query_terms = set(re.findall(r"\w+", query.lower()))
    scored: list[tuple[int, dict[str, Any]]] = []
    for doc in safe_universe:
        doc_terms = set(re.findall(r"\w+", f"{doc['title']} {doc['content']}".lower()))
        overlap = len(query_terms & doc_terms)
        scored.append((overlap, doc))

    scored.sort(key=lambda item: item[0], reverse=True)
    return [doc for score, doc in scored[:top_k] if score > 0]


# =============================================================================
# 5. Nós do Grafo LangGraph
# =============================================================================
def guardrail_input_node(state: AgentState) -> dict[str, Any]:
    last_msg = state["messages"][-1]
    raw_text = str(last_msg.content)
    lower = raw_text.lower()

    if any(pat in lower for pat in INJECTION_PATTERNS):
        return {
            "sanitized_input": "",
            "pii_redacted": False,
            "blocked_reason": "prompt_injection_detected",
            "route": "blocked",
            "audit_trail": [*state.get("audit_trail", []), "guardrail_input:blocked"],
        }

    sanitized, changed = redact_pii(raw_text)
    return {
        "sanitized_input": sanitized,
        "pii_redacted": changed,
        "blocked_reason": None,
        "audit_trail": [
            *state.get("audit_trail", []),
            f"guardrail_input:ok(pii_redacted={changed})",
        ],
    }


def opa_authorize_node(state: AgentState) -> dict[str, Any]:
    if state.get("blocked_reason"):
        return {"route": "blocked"}

    auth = AuthContext(**state["auth"])
    decision = evaluate_policy_opa(auth)
    if not decision.allow:
        return {
            "policy": decision.model_dump(),
            "blocked_reason": f"opa_denied:{decision.reason}",
            "route": "blocked",
            "audit_trail": [*state["audit_trail"], f"opa:deny({decision.reason})"],
        }

    return {
        "policy": decision.model_dump(),
        "audit_trail": [
            *state["audit_trail"],
            f"opa:allow(domains={decision.allowed_domains})",
        ],
    }


def router_node(state: AgentState) -> dict[str, Any]:
    """Roteamento rápido determinístico (Camada 1 da cascata)."""
    text = state["sanitized_input"].lower()
    if any(k in text for k in ("pagar", "aprovar pagamento", "transferir")):
        route: Literal["rag", "payment_write", "general", "blocked"] = "payment_write"
    elif any(k in text for k in ("fatura", "câmbio", "cambio", "acc-", "regra", "política")):
        route = "rag"
    else:
        route = "general"

    return {
        "route": route,
        "audit_trail": [*state["audit_trail"], f"router:{route}"],
    }


def rag_specialist_node(state: AgentState) -> dict[str, Any]:
    auth = AuthContext(**state["auth"])
    policy = PolicyDecision(**state["policy"])

    # Pre-filtering ANTES do Top-K usando o filtro autorizado pelo OPA
    docs = search_kb_with_prefilter(
        query=state["sanitized_input"],
        tenant_id=auth.tenant_id,
        allowed_domains=policy.allowed_domains,
        top_k=2,
    )

    # Demonstra trimming seguro antes de montar contexto para o LLM
    safe_history = trim_messages_safely(state["messages"], max_messages=6)

    if not docs:
        reply = (
            "Não encontrei documentos autorizados para o seu perfil/domínio "
            f"(escopo permitido: {', '.join(policy.allowed_domains)})."
        )
    else:
        citations = "; ".join(f"[{d['id']}] {d['title']}: {d['content']}" for d in docs)
        reply = f"Baseado nos documentos autorizados ({len(safe_history)} msgs no contexto): {citations}"

    return {
        "retrieved_docs": docs,
        "messages": [AIMessage(content=reply)],
        "audit_trail": [*state["audit_trail"], f"rag:found({len(docs)})"],
    }


def payment_write_hitl_node(state: AgentState) -> dict[str, Any]:
    """Tool `write`: pausa o grafo com `interrupt()` para aprovação humana (HITL)."""
    auth = AuthContext(**state["auth"])
    action = {
        "tool": "approve_payment",
        "mode": "write",
        "tenant_id": auth.tenant_id,
        "requested_by": auth.user_id,
        "summary": state["sanitized_input"],
        "idempotency_key": f"{auth.tenant_id}:{auth.session_id}:pay-1",
    }

    # Pausa a execução no Checkpointer e devolve payload estruturado ao canal/UI
    human_decision = interrupt(
        {
            "type": "hitl_approval_required",
            "action": action,
            "message": "Ação mutating detectada. Confirme para executar com idempotency_key.",
        }
    )

    if isinstance(human_decision, dict) and human_decision.get("approved") is True:
        reply = (
            f"Pagamento executado com sucesso (idempotency_key={action['idempotency_key']})."
        )
        status = "payment_write:executed"
    else:
        reply = "Ação de pagamento cancelada pelo usuário."
        status = "payment_write:rejected"

    return {
        "pending_action": action,
        "messages": [AIMessage(content=reply)],
        "audit_trail": [*state["audit_trail"], status],
    }


def general_assistant_node(state: AgentState) -> dict[str, Any]:
    safe_history = trim_messages_safely(state["messages"], max_messages=6)
    turns = sum(1 for m in safe_history if isinstance(m, HumanMessage))
    reply = (
        f"Entendido! (turno #{turns} na sessão segura). "
        f"Recebi: '{state['sanitized_input']}'"
    )
    return {
        "messages": [AIMessage(content=reply)],
        "audit_trail": [*state["audit_trail"], f"general:turn({turns})"],
    }


def blocked_node(state: AgentState) -> dict[str, Any]:
    reason = state.get("blocked_reason") or "policy_blocked"
    return {
        "messages": [
            AIMessage(content=f"Requisição bloqueada pela política de segurança ({reason}).")
        ],
        "audit_trail": [*state["audit_trail"], f"blocked:{reason}"],
    }


# =============================================================================
# 6. Montagem do Grafo Compilado com Checkpointer
# =============================================================================
def route_after_opa(state: AgentState) -> str:
    return "blocked" if state.get("blocked_reason") else "router"


def route_after_router(state: AgentState) -> str:
    return state["route"]


def build_orchestrator(checkpointer: MemorySaver | None = None):
    graph = StateGraph(AgentState)

    graph.add_node("guardrail_input", guardrail_input_node)
    graph.add_node("opa_authorize", opa_authorize_node)
    graph.add_node("router", router_node)
    graph.add_node("rag", rag_specialist_node)
    graph.add_node("payment_write", payment_write_hitl_node)
    graph.add_node("general", general_assistant_node)
    graph.add_node("blocked", blocked_node)

    graph.add_edge(START, "guardrail_input")
    graph.add_edge("guardrail_input", "opa_authorize")
    graph.add_conditional_edges(
        "opa_authorize",
        route_after_opa,
        {"blocked": "blocked", "router": "router"},
    )
    graph.add_conditional_edges(
        "router",
        route_after_router,
        {
            "rag": "rag",
            "payment_write": "payment_write",
            "general": "general",
            "blocked": "blocked",
        },
    )
    graph.add_edge("rag", END)
    graph.add_edge("payment_write", END)
    graph.add_edge("general", END)
    graph.add_edge("blocked", END)

    return graph.compile(checkpointer=checkpointer or MemorySaver())


def make_config(auth: AuthContext) -> dict[str, Any]:
    return {
        "configurable": {"thread_id": auth.thread_id},
        "recursion_limit": 10,
    }


__all__ = [
    "AuthContext",
    "Command",
    "build_orchestrator",
    "make_config",
    "trim_messages_safely",
]
