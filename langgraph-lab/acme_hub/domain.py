"""Camada de Domínio (Hexagonal) — Knowledge Base Híbrida e Tickets isolados por tenant e owner.

Reutilizada tanto pelo grafo LangGraph (`graph.py`) quanto pelo servidor MCP (`mcp_server.py`),
garantindo que nenhum Inbound Adapter pule o Pre-Filter de segurança.
"""

from __future__ import annotations

from typing import Any

from acme_hub.ports import EmbeddingPort
from acme_hub.retrieval import HybridRetriever, LocalHashEmbedder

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

_DEFAULT_RETRIEVER = HybridRetriever(KB_DOCUMENTS, embedder=LocalHashEmbedder())


def build_retriever(embedder: EmbeddingPort | None = None) -> HybridRetriever:
    """Cria instância de HybridRetriever injetando embedder Local ou AWS Titan v2."""
    return HybridRetriever(KB_DOCUMENTS, embedder=embedder or LocalHashEmbedder())


def search_kb_with_prefilter(
    query: str,
    tenant_id: str,
    user_id: str,
    allowed_domains: list[str],
    top_k: int = 2,
    retriever: HybridRetriever | None = None,
) -> list[dict[str, Any]]:
    """Aplica Pre-Filtering (tenant_id + allowed_domains + owner_id) ANTES do BM25 + Vetor + RRF."""
    engine = retriever or _DEFAULT_RETRIEVER
    return engine.search(
        query=query,
        tenant_id=tenant_id,
        user_id=user_id,
        allowed_domains=allowed_domains,
        top_k=top_k,
    )


def get_ticket_scoped(ticket_id: str, tenant_id: str) -> dict[str, Any] | None:
    """Consulta ticket garantindo isolamento estrito por `tenant_id`."""
    ticket = TICKETS_DB.get(ticket_id.upper())
    if not ticket or ticket["tenant_id"] != tenant_id:
        return None
    return ticket
