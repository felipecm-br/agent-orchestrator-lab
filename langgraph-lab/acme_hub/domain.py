"""Camada de Domínio (Hexagonal) — Knowledge Base e Tickets isolados por tenant e owner.

Reutilizada tanto pelo grafo LangGraph (`graph.py`) quanto pelo servidor MCP (`mcp_server.py`),
garantindo que nenhum Inbound Adapter pule o Pre-Filter de segurança.
"""

from __future__ import annotations

import re
from typing import Any

KB_DOCUMENTS: list[dict[str, Any]] = [
    {
        "id": "doc-pub-01",
        "tenant_id": "org-alpha",
        "domain": "public_docs",
        "owner_id": None,
        "title": "Guia de Erros da API (ERR-104 e RATE-429)",
        "content": (
            "O erro ERR-104 indica token expirado; RATE-429 indica limite de 100 req/min atingido. "
            "Use backoff exponencial."
        ),
    },
    {
        "id": "doc-ops-01",
        "tenant_id": "org-alpha",
        "domain": "ops_playbooks",
        "owner_id": None,
        "title": "Playbook Interno de Escalonamento Tier-2",
        "content": (
            "Tickets P1 sem resposta em 15 minutos devem ser escalados para o plantão SRE "
            "via canal #ops-oncall."
        ),
    },
    {
        "id": "doc-bill-01",
        "tenant_id": "org-alpha",
        "domain": "billing_contracts",
        "owner_id": None,
        "title": "Contrato Enterprise & Política de Reembolso (CONT-2026-88)",
        "content": (
            "Reembolsos acima de R$ 500 exigem role admin, aprovação explícita (HITL) "
            "e idempotency_key obrigatória."
        ),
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


def search_kb_with_prefilter(
    query: str,
    tenant_id: str,
    user_id: str,
    allowed_domains: list[str],
    top_k: int = 2,
) -> list[dict[str, Any]]:
    """Aplica Pre-Filtering (tenant_id + allowed_domains + owner_id) ANTES do Top-K."""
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
    """Consulta ticket garantindo isolamento estrito por `tenant_id`."""
    ticket = TICKETS_DB.get(ticket_id.upper())
    if not ticket or ticket["tenant_id"] != tenant_id:
        return None
    return ticket
