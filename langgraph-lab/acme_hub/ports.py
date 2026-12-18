"""Outbound Ports (Arquitetura Hexagonal) — desacoplam o núcleo de providers AWS/locais."""

from __future__ import annotations

from typing import Any, Protocol

from langchain_core.messages import AnyMessage


class SynthesizerPort(Protocol):
    """Gera respostas finais para o especialista RAG e o assistente geral."""

    def synthesize_rag(
        self,
        *,
        query: str,
        docs: list[dict[str, Any]],
        history: list[AnyMessage],
        allowed_domains: list[str],
    ) -> str: ...

    def synthesize_general(
        self,
        *,
        query: str,
        history: list[AnyMessage],
    ) -> str: ...


class EmbeddingPort(Protocol):
    """Gera vetores normalizados para busca semântica (ex.: Amazon Titan Embeddings v2)."""

    def embed(self, text: str) -> list[float]: ...
