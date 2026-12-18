"""Inbound Adapter LangGraph — Grafo, Especialistas, Checkpointer e HITL.

Desacoplado de provedor via Outbound Ports (`SynthesizerPort`, `GuardrailPort`,
`HybridRetriever`, `BaseCheckpointSaver`): roda 100% local ou na AWS.
"""

from __future__ import annotations

import re
from typing import Any

from langchain_core.messages import AIMessage
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from acme_hub.adapters.local import LocalGuardrail, LocalSynthesizer
from acme_hub.domain import build_retriever, get_ticket_scoped, search_kb_with_prefilter
from acme_hub.memory import trim_messages_safely
from acme_hub.models import AgentState, AuthContext, PolicyDecision, RouteName
from acme_hub.ports import GuardrailPort, SynthesizerPort
from acme_hub.retrieval import HybridRetriever
from acme_hub.security import evaluate_policy


def policy_gate_node(state: AgentState) -> dict[str, Any]:
    if state.get("blocked_reason"):
        return {"route": "blocked"}

    auth = AuthContext(**state["auth"])
    decision = evaluate_policy(auth)
    if not decision.allow:
        return {
            "policy": decision.model_dump(),
            "blocked_reason": f"policy_denied:{decision.reason}",
            "route": "blocked",
            "audit_trail": [*state["audit_trail"], f"policy:deny({decision.reason})"],
        }

    return {
        "policy": decision.model_dump(),
        "audit_trail": [
            *state["audit_trail"],
            f"policy:allow(domains={decision.allowed_domains})",
        ],
    }


def router_node(state: AgentState) -> dict[str, Any]:
    """Camada 1 da cascata de roteamento (regras determinísticas, 0 tokens)."""
    text = state["sanitized_input"].lower()
    if any(k in text for k in ("aprovar reembolso", "estornar", "refund")):
        route: RouteName = "billing_refund"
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
    """Tool `write` crítica: exige role `admin` no Policy Gate + `interrupt()` (HITL)."""
    auth = AuthContext(**state["auth"])
    policy = PolicyDecision(**state["policy"])

    if not policy.can_approve_refund:
        return {
            "blocked_reason": "policy_denied:admin_role_required",
            "messages": [
                AIMessage(
                    content="Ação bloqueada: somente role 'admin' pode aprovar reembolsos."
                )
            ],
            "audit_trail": [*state["audit_trail"], "billing_refund:denied"],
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
            "message": (
                "Ação crítica de reembolso detectada. Confirme para executar com idempotency_key."
            ),
        }
    )

    if isinstance(human_decision, dict) and human_decision.get("approved") is True:
        reply = f"Reembolso aprovado e executado (idempotency_key={action['idempotency_key']})."
        status = "billing_refund:executed"
    else:
        reply = "Solicitação de reembolso cancelada pelo aprovador."
        status = "billing_refund:rejected"

    return {
        "pending_action": action,
        "messages": [AIMessage(content=reply)],
        "audit_trail": [*state["audit_trail"], status],
    }


def blocked_node(state: AgentState) -> dict[str, Any]:
    reason = state.get("blocked_reason") or "policy_blocked"
    return {
        "messages": [
            AIMessage(content=f"Requisição bloqueada pela política de segurança ({reason}).")
        ],
        "audit_trail": [*state["audit_trail"], f"blocked:{reason}"],
    }


def _route_after_policy(state: AgentState) -> str:
    return "blocked" if state.get("blocked_reason") else "router"


def _route_after_router(state: AgentState) -> str:
    return state["route"]


def build_orchestrator(
    checkpointer: BaseCheckpointSaver[Any] | None = None,
    synthesizer: SynthesizerPort | None = None,
    guardrail: GuardrailPort | None = None,
    retriever: HybridRetriever | None = None,
    max_history_messages: int = 6,
):
    """Monta e compila o grafo injetando adapters (Local ou AWS)."""
    synth: SynthesizerPort = synthesizer or LocalSynthesizer()
    guard: GuardrailPort = guardrail or LocalGuardrail()
    ret: HybridRetriever = retriever or build_retriever()

    def guardrail_input_node(state: AgentState) -> dict[str, Any]:
        raw_text = str(state["messages"][-1].content)
        verdict = guard.evaluate_input(raw_text)
        if not verdict.allowed:
            return {
                "sanitized_input": "",
                "pii_redacted": verdict.pii_redacted,
                "blocked_reason": verdict.blocked_reason or "guardrail_blocked",
                "route": "blocked",
                "audit_trail": [
                    *state.get("audit_trail", []),
                    f"guardrail({verdict.source}):blocked",
                ],
            }
        return {
            "sanitized_input": verdict.sanitized_text,
            "pii_redacted": verdict.pii_redacted,
            "blocked_reason": None,
            "audit_trail": [
                *state.get("audit_trail", []),
                f"guardrail({verdict.source}):ok(pii_redacted={verdict.pii_redacted})",
            ],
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
            retriever=ret,
        )
        safe_history = trim_messages_safely(
            state["messages"], max_messages=max_history_messages
        )
        reply = synth.synthesize_rag(
            query=state["sanitized_input"],
            docs=docs,
            history=safe_history,
            allowed_domains=policy.allowed_domains,
        )
        return {
            "retrieved_docs": docs,
            "messages": [AIMessage(content=reply)],
            "audit_trail": [*state["audit_trail"], f"docs_rag:found({len(docs)})"],
        }

    def general_assistant_node(state: AgentState) -> dict[str, Any]:
        safe_history = trim_messages_safely(
            state["messages"], max_messages=max_history_messages
        )
        reply = synth.synthesize_general(
            query=state["sanitized_input"],
            history=safe_history,
        )
        return {
            "messages": [AIMessage(content=reply)],
            "audit_trail": [*state["audit_trail"], "general:answered"],
        }

    graph = StateGraph(AgentState)

    graph.add_node("guardrail_input", guardrail_input_node)
    graph.add_node("policy_gate", policy_gate_node)
    graph.add_node("router", router_node)
    graph.add_node("docs_rag", docs_rag_specialist_node)
    graph.add_node("tickets", tickets_specialist_node)
    graph.add_node("billing_refund", billing_refund_hitl_node)
    graph.add_node("general", general_assistant_node)
    graph.add_node("blocked", blocked_node)

    graph.add_edge(START, "guardrail_input")
    graph.add_edge("guardrail_input", "policy_gate")
    graph.add_conditional_edges(
        "policy_gate",
        _route_after_policy,
        {"blocked": "blocked", "router": "router"},
    )
    graph.add_conditional_edges(
        "router",
        _route_after_router,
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
