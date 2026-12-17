"""Acme Hub — Orquestrador Multiagente Multi-Tenant com LangGraph.

Case de referência genérico (SaaS Helpdesk & Operações) que demonstra em código
100% local (sem custo AWS) os pilares de produção:
  1. Estado tipado (`AgentState`) + reducer `add_messages`
  2. Checkpointer isolado por `thread_id` (`TENANT#org#USER#id#SESSION#id`)
  3. Input Guardrail determinístico (PII redaction + detecção de prompt injection)
  4. Policy Gate estilo OPA (ABAC fail-closed: `member`, `operator`, `admin`)
  5. Trimming seguro de memória (nunca quebra par `tool_calls` -> `ToolMessage`)
  6. RAG com Pre-Filtering obrigatório (`tenant_id` + `allowed_domains` + `owner_id`) ANTES do Top-K
  7. Human-in-the-Loop (`interrupt` + `Command(resume=...)`) para ação crítica `approve_refund`
"""

from __future__ import annotations

import re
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
    """Decisão retornada pelo Policy Gate (espelha o contrato Rego/OPA)."""

    allow: bool = False
    reason: str = "default_deny"
    allowed_domains: list[str] = Field(default_factory=list)
    can_approve_refund: bool = False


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
    route: Literal["docs_rag", "tickets", "billing_refund", "general", "blocked"]
    retrieved_docs: list[dict[str, Any]]
    pending_action: dict[str, Any] | None
    audit_trail: list[str]


# =============================================================================
# 3. Knowledge Base Multi-Tenant (Acme Hub: 4 Domínios + Isolamento por Org/Owner)
# =============================================================================
KB_DOCUMENTS: list[dict[str, Any]] = [
    {
        "id": "doc-pub-01",
        "tenant_id": "org-alpha",
        "domain": "public_docs",
        "owner_id": None,
        "title": "Guia de Erros da API (ERR-104 e RATE-429)",
        "content": "O erro ERR-104 indica token expirado; RATE-429 indica limite de 100 req/min atingido. Use backoff exponencial.",
    },
    {
        "id": "doc-ops-01",
        "tenant_id": "org-alpha",
        "domain": "ops_playbooks",
        "owner_id": None,
        "title": "Playbook Interno de Escalonamento Tier-2",
        "content": "Tickets P1 sem resposta em 15 minutos devem ser escalados para o plantão SRE via canal #ops-oncall.",
    },
    {
        "id": "doc-bill-01",
        "tenant_id": "org-alpha",
        "domain": "billing_contracts",
        "owner_id": None,
        "title": "Contrato Enterprise & Política de Reembolso (CONT-2026-88)",
        "content": "Reembolsos acima de R$ 500 exigem role admin, aprovação explícita (HITL) e idempotency_key obrigatória.",
    },
    {
        "id": "doc-note-alice",
        "tenant_id": "org-alpha",
        "domain": "user_notes",
        "owner_id": "user-alice",
        "title": "Anotação Pessoal da Alice",
        "content": "Lembrete privado da Alice sobre revisão do ticket TKT-402 na sexta-feira.",
    },
    {
        "id": "doc-other-org",
        "tenant_id": "org-beta",
        "domain": "public_docs",
        "owner_id": None,
        "title": "Documento Confidencial da Org Beta",
        "content": "Guia exclusivo do tenant org-beta — jamais pode vazar para org-alpha.",
    },
]

TICKETS_DB: dict[str, dict[str, Any]] = {
    "TKT-402": {
        "ticket_id": "TKT-402",
        "tenant_id": "org-alpha",
        "status": "in_progress",
        "priority": "P2",
        "summary": "Latência intermitente no webhook de integração.",
    },
    "TKT-999": {
        "ticket_id": "TKT-999",
        "tenant_id": "org-beta",
        "status": "open",
        "priority": "P1",
        "summary": "Ticket privado de outro tenant (org-beta).",
    },
}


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
        "member": ["public_docs", "user_notes"],
        "operator": ["public_docs", "ops_playbooks", "user_notes"],
        "admin": ["public_docs", "ops_playbooks", "billing_contracts", "user_notes"],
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
        can_approve_refund="admin" in auth.roles,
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
    query: str,
    tenant_id: str,
    user_id: str,
    allowed_domains: list[str],
    top_k: int = 2,
) -> list[dict[str, Any]]:
    """Pre-Filtering obrigatório (`tenant_id` + `allowed_domains` + `owner_id`) ANTES do Top-K."""
    safe_universe = [
        doc
        for doc in KB_DOCUMENTS
        if doc["tenant_id"] == tenant_id
        and doc["domain"] in allowed_domains
        and (doc["owner_id"] is None or doc["owner_id"] == user_id)
    ]
    query_terms = {t for t in re.findall(r"\w+", query.lower()) if len(t) > 2}
    scored: list[tuple[int, dict[str, Any]]] = []
    for doc in safe_universe:
        doc_terms = {
            t
            for t in re.findall(r"\w+", f"{doc['title']} {doc['content']}".lower())
            if len(t) > 2
        }
        overlap = len(query_terms & doc_terms)
        scored.append((overlap, doc))

    scored.sort(key=lambda item: item[0], reverse=True)
    return [doc for score, doc in scored[:top_k] if score > 0]


def get_ticket_scoped(ticket_id: str, tenant_id: str) -> dict[str, Any] | None:
    """Consulta ticket garantindo isolamento estrito por tenant_id."""
    ticket = TICKETS_DB.get(ticket_id.upper())
    if not ticket or ticket["tenant_id"] != tenant_id:
        return None
    return ticket


# =============================================================================
# 5. Nós do Grafo LangGraph (Especialistas do Acme Hub)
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
    """Roteamento determinístico (Camada 1 da cascata)."""
    text = state["sanitized_input"].lower()
    if any(k in text for k in ("aprovar reembolso", "estornar", "refund")):
        route: Literal["docs_rag", "tickets", "billing_refund", "general", "blocked"] = (
            "billing_refund"
        )
    elif "tkt-" in text or "ticket" in text or "chamado" in text:
        route = "tickets"
    elif any(
        k in text
        for k in (
            "err-",
            "rate-429",
            "playbook",
            "contrato",
            "reembolso",
            "anotação",
            "lembrete",
            "sla",
            "escalonamento",
        )
    ):
        route = "docs_rag"
    else:
        route = "general"

    return {
        "route": route,
        "audit_trail": [*state["audit_trail"], f"router:{route}"],
    }


def docs_rag_specialist_node(state: AgentState) -> dict[str, Any]:
    auth = AuthContext(**state["auth"])
    policy = PolicyDecision(**state["policy"])

    docs = search_kb_with_prefilter(
        query=state["sanitized_input"],
        tenant_id=auth.tenant_id,
        user_id=auth.user_id,
        allowed_domains=policy.allowed_domains,
        top_k=2,
    )
    safe_history = trim_messages_safely(state["messages"], max_messages=6)

    if not docs:
        reply = (
            "Não encontrei documentos autorizados para o seu perfil "
            f"(domínios permitidos: {', '.join(policy.allowed_domains)})."
        )
    else:
        citations = "; ".join(f"[{d['id']}] {d['title']}: {d['content']}" for d in docs)
        reply = f"Documentos autorizados ({len(safe_history)} msgs no contexto): {citations}"

    return {
        "retrieved_docs": docs,
        "messages": [AIMessage(content=reply)],
        "audit_trail": [*state["audit_trail"], f"docs_rag:found({len(docs)})"],
    }


def tickets_specialist_node(state: AgentState) -> dict[str, Any]:
    auth = AuthContext(**state["auth"])
    match = re.search(r"tkt-\d+", state["sanitized_input"], re.IGNORECASE)
    if match:
        ticket_id = match.group(0).upper()
        ticket = get_ticket_scoped(ticket_id, auth.tenant_id)
        if ticket:
            reply = (
                f"Ticket {ticket['ticket_id']} [{ticket['priority']}] "
                f"status={ticket['status']}: {ticket['summary']}"
            )
        else:
            reply = f"Ticket {ticket_id} não encontrado no workspace {auth.tenant_id}."
    else:
        reply = "Informe o código do ticket (ex.: TKT-402) para consultar o status."

    return {
        "messages": [AIMessage(content=reply)],
        "audit_trail": [*state["audit_trail"], "tickets:checked"],
    }


def billing_refund_hitl_node(state: AgentState) -> dict[str, Any]:
    """Tool `write` crítica: exige role `admin` no OPA + `interrupt()` (HITL)."""
    auth = AuthContext(**state["auth"])
    policy = PolicyDecision(**state["policy"])

    if not policy.can_approve_refund:
        return {
            "blocked_reason": "opa_denied:admin_role_required",
            "messages": [
                AIMessage(
                    content="Ação bloqueada pelo OPA: somente role 'admin' pode aprovar reembolsos."
                )
            ],
            "audit_trail": [*state["audit_trail"], "billing_refund:opa_denied"],
        }

    action = {
        "tool": "approve_refund",
        "mode": "write",
        "tenant_id": auth.tenant_id,
        "requested_by": auth.user_id,
        "summary": state["sanitized_input"],
        "idempotency_key": f"{auth.tenant_id}:{auth.session_id}:refund-1",
    }

    human_decision = interrupt(
        {
            "type": "hitl_approval_required",
            "action": action,
            "message": "Ação crítica de reembolso detectada. Confirme para executar com idempotency_key.",
        }
    )

    if isinstance(human_decision, dict) and human_decision.get("approved") is True:
        reply = (
            f"Reembolso aprovado e executado (idempotency_key={action['idempotency_key']})."
        )
        status = "billing_refund:executed"
    else:
        reply = "Solicitação de reembolso cancelada pelo aprovador."
        status = "billing_refund:rejected"

    return {
        "pending_action": action,
        "messages": [AIMessage(content=reply)],
        "audit_trail": [*state["audit_trail"], status],
    }


def general_assistant_node(state: AgentState) -> dict[str, Any]:
    safe_history = trim_messages_safely(state["messages"], max_messages=6)
    turns = sum(1 for m in safe_history if isinstance(m, HumanMessage))
    reply = (
        f"Acme Hub pronto! (turno #{turns} na sessão segura). "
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
    graph.add_node("docs_rag", docs_rag_specialist_node)
    graph.add_node("tickets", tickets_specialist_node)
    graph.add_node("billing_refund", billing_refund_hitl_node)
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
            "docs_rag": "docs_rag",
            "tickets": "tickets",
            "billing_refund": "billing_refund",
            "general": "general",
            "blocked": "blocked",
        },
    )
    graph.add_edge("docs_rag", END)
    graph.add_edge("tickets", END)
    graph.add_edge("billing_refund", END)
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
    "get_ticket_scoped",
    "make_config",
    "search_kb_with_prefilter",
    "trim_messages_safely",
]
