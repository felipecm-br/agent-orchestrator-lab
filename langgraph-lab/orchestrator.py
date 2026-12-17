"""Agente Financeiro Doméstico — Orquestrador Multiagente Multi-Tenant com LangGraph.

Mantém a arquitetura enxuta (100% local, zero custo AWS) demonstrando na prática
os pilares essenciais para entrevistas e estudo:
  1. Estado tipado (`AgentState`) + reducer `add_messages`
  2. Checkpointer isolado por `thread_id` (`TENANT#family#USER#id#SESSION#id`)
  3. Input Guardrail determinístico (PII redaction + detecção de prompt injection)
  4. Policy Gate estilo OPA (ABAC fail-closed: `dependent`, `partner`, `owner_admin`)
  5. Trimming seguro de memória (nunca quebra par `tool_calls` -> `ToolMessage`)
  6. RAG com Pre-Filtering obrigatório (`tenant_id` + `allowed_domains` + `owner_id`) ANTES do Top-K
  7. Human-in-the-Loop (`interrupt` + `Command(resume=...)`) para pagamento de conta (`write`)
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
    can_view_bills: bool = False
    can_approve_payment: bool = False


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
    route: Literal["finance_rag", "bills", "bill_payment", "general", "blocked"]
    retrieved_docs: list[dict[str, Any]]
    pending_action: dict[str, Any] | None
    audit_trail: list[str]


# =============================================================================
# 3. Knowledge Base Doméstica (4 Domínios + Isolamento por Família/Membro)
# =============================================================================
KB_DOCUMENTS: list[dict[str, Any]] = [
    {
        "id": "doc-rules-01",
        "tenant_id": "family-silva",
        "domain": "household_rules",
        "owner_id": None,
        "title": "Regras de Orçamento & Mesada (META-2026-RESERVA)",
        "content": "Orçamento mensal de lazer é R$ 600, mesada semanal é R$ 50 e a meta META-2026-RESERVA poupa 20% da renda.",
    },
    {
        "id": "doc-bills-01",
        "tenant_id": "family-silva",
        "domain": "bills_cashflow",
        "owner_id": None,
        "title": "Calendário de Contas Fixas & Mercado",
        "content": "Conta de luz vence dia 10, internet dia 15 e o teto mensal de supermercado é R$ 2.200.",
    },
    {
        "id": "doc-inv-01",
        "tenant_id": "family-silva",
        "domain": "investments_docs",
        "owner_id": None,
        "title": "Reserva de Emergência & Apólice (APOLICE-AUTO-2026)",
        "content": "Reserva mantida em Tesouro Selic (6 meses de custo fixo) e seguro do carro registrado sob APOLICE-AUTO-2026.",
    },
    {
        "id": "doc-note-ana",
        "tenant_id": "family-silva",
        "domain": "personal_notes",
        "owner_id": "user-ana",
        "title": "Meta Pessoal da Ana",
        "content": "Anotação privada da Ana: guardar R$ 150/mês para comprar uma bicicleta nova.",
    },
    {
        "id": "doc-other-family",
        "tenant_id": "family-souza",
        "domain": "bills_cashflow",
        "owner_id": None,
        "title": "Contas Privadas da Família Souza",
        "content": "Dados financeiros de outra família — jamais podem vazar para family-silva.",
    },
]

BILLS_DB: dict[str, dict[str, Any]] = {
    "CONTA-LUZ-12": {
        "bill_id": "CONTA-LUZ-12",
        "tenant_id": "family-silva",
        "status": "pending",
        "due_date": "2026-12-10",
        "amount_brl": 285.50,
        "description": "Energia elétrica - referência Dezembro",
    },
    "CONTA-SOUZA-99": {
        "bill_id": "CONTA-SOUZA-99",
        "tenant_id": "family-souza",
        "status": "pending",
        "due_date": "2026-12-12",
        "amount_brl": 410.00,
        "description": "Conta privada de outra família.",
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
        "dependent": ["household_rules", "personal_notes"],
        "partner": ["household_rules", "bills_cashflow", "personal_notes"],
        "owner_admin": [
            "household_rules",
            "bills_cashflow",
            "investments_docs",
            "personal_notes",
        ],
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
        can_view_bills="bills_cashflow" in domains,
        can_approve_payment="owner_admin" in auth.roles,
    )


def trim_messages_safely(
    messages: list[AnyMessage], max_messages: int = 6
) -> list[AnyMessage]:
    """Corta histórico sem NUNCA deixar um ToolMessage órfão sem o AIMessage(tool_calls) anterior."""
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


def get_bill_scoped(bill_id: str, tenant_id: str) -> dict[str, Any] | None:
    """Consulta conta garantindo isolamento estrito por família (`tenant_id`)."""
    bill = BILLS_DB.get(bill_id.upper())
    if not bill or bill["tenant_id"] != tenant_id:
        return None
    return bill


# =============================================================================
# 5. Nós do Grafo LangGraph (Especialistas de Finanças Domésticas)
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
    if any(k in text for k in ("pagar conta", "aprovar pagamento", "quitar conta")):
        route: Literal["finance_rag", "bills", "bill_payment", "general", "blocked"] = (
            "bill_payment"
        )
    elif "conta-" in text or "status da conta" in text:
        route = "bills"
    elif any(
        k in text
        for k in (
            "orçamento",
            "mesada",
            "meta-",
            "reserva",
            "apolice-",
            "apólice",
            "tesouro",
            "mercado",
            "luz",
            "anotação",
            "bicicleta",
        )
    ):
        route = "finance_rag"
    else:
        route = "general"

    return {
        "route": route,
        "audit_trail": [*state["audit_trail"], f"router:{route}"],
    }


def finance_rag_specialist_node(state: AgentState) -> dict[str, Any]:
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
            "Não encontrei registros financeiros autorizados para o seu perfil "
            f"(domínios permitidos: {', '.join(policy.allowed_domains)})."
        )
    else:
        citations = "; ".join(f"[{d['id']}] {d['title']}: {d['content']}" for d in docs)
        reply = f"Registros autorizados ({len(safe_history)} msgs no contexto): {citations}"

    return {
        "retrieved_docs": docs,
        "messages": [AIMessage(content=reply)],
        "audit_trail": [*state["audit_trail"], f"finance_rag:found({len(docs)})"],
    }


def bills_specialist_node(state: AgentState) -> dict[str, Any]:
    auth = AuthContext(**state["auth"])
    policy = PolicyDecision(**state["policy"])

    if not policy.can_view_bills:
        return {
            "blocked_reason": "opa_denied:bills_domain_required",
            "messages": [
                AIMessage(
                    content="Acesso bloqueado pelo OPA: seu perfil não pode consultar contas da casa."
                )
            ],
            "audit_trail": [*state["audit_trail"], "bills:opa_denied"],
        }

    match = re.search(r"conta-[a-z0-9-]+", state["sanitized_input"], re.IGNORECASE)
    if match:
        bill_id = match.group(0).upper()
        bill = get_bill_scoped(bill_id, auth.tenant_id)
        if bill:
            reply = (
                f"Conta {bill['bill_id']} (R$ {bill['amount_brl']:.2f}, vence {bill['due_date']}) "
                f"status={bill['status']}: {bill['description']}"
            )
        else:
            reply = f"Conta {bill_id} não encontrada para a família {auth.tenant_id}."
    else:
        reply = "Informe o código da conta (ex.: CONTA-LUZ-12) para consultar o status."

    return {
        "messages": [AIMessage(content=reply)],
        "audit_trail": [*state["audit_trail"], "bills:checked"],
    }


def bill_payment_hitl_node(state: AgentState) -> dict[str, Any]:
    """Tool `write` crítica: exige role `owner_admin` no OPA + `interrupt()` (HITL)."""
    auth = AuthContext(**state["auth"])
    policy = PolicyDecision(**state["policy"])

    if not policy.can_approve_payment:
        return {
            "blocked_reason": "opa_denied:owner_admin_required",
            "messages": [
                AIMessage(
                    content="Ação bloqueada pelo OPA: somente role 'owner_admin' pode aprovar pagamentos."
                )
            ],
            "audit_trail": [*state["audit_trail"], "bill_payment:opa_denied"],
        }

    action = {
        "tool": "approve_bill_payment",
        "mode": "write",
        "tenant_id": auth.tenant_id,
        "requested_by": auth.user_id,
        "summary": state["sanitized_input"],
        "idempotency_key": f"{auth.tenant_id}:{auth.session_id}:pay-1",
    }

    human_decision = interrupt(
        {
            "type": "hitl_approval_required",
            "action": action,
            "message": "Pagamento doméstico detectado. Confirme para executar com idempotency_key.",
        }
    )

    if isinstance(human_decision, dict) and human_decision.get("approved") is True:
        reply = (
            f"Pagamento confirmado e agendado (idempotency_key={action['idempotency_key']})."
        )
        status = "bill_payment:executed"
    else:
        reply = "Pagamento cancelado pelo responsável."
        status = "bill_payment:rejected"

    return {
        "pending_action": action,
        "messages": [AIMessage(content=reply)],
        "audit_trail": [*state["audit_trail"], status],
    }


def general_assistant_node(state: AgentState) -> dict[str, Any]:
    safe_history = trim_messages_safely(state["messages"], max_messages=6)
    turns = sum(1 for m in safe_history if isinstance(m, HumanMessage))
    reply = (
        f"Agente Financeiro Doméstico pronto! (turno #{turns} na sessão segura). "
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
    graph.add_node("finance_rag", finance_rag_specialist_node)
    graph.add_node("bills", bills_specialist_node)
    graph.add_node("bill_payment", bill_payment_hitl_node)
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
            "finance_rag": "finance_rag",
            "bills": "bills",
            "bill_payment": "bill_payment",
            "general": "general",
            "blocked": "blocked",
        },
    )
    graph.add_edge("finance_rag", END)
    graph.add_edge("bills", END)
    graph.add_edge("bill_payment", END)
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
    "get_bill_scoped",
    "make_config",
    "search_kb_with_prefilter",
    "trim_messages_safely",
]
