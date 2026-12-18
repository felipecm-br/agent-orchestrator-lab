"""Outbound Ports (Arquitetura Hexagonal) — desacoplam o núcleo de providers AWS/locais."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

from langchain_core.messages import AnyMessage

from acme_hub.models import AuthContext


@dataclass(frozen=True)
class GuardrailVerdict:
    allowed: bool
    sanitized_text: str
    pii_redacted: bool = False
    blocked_reason: str | None = None
    source: str = "local"


@dataclass(frozen=True)
class TraceEvent:
    trace_id: str
    session_id: str
    tenant_id: str
    route: str
    latency_ms: float
    status: str
    mode: str
    metadata: dict[str, Any] = field(default_factory=dict)


class SynthesizerPort(Protocol):
    """Gera respostas finais (síncrono ou streaming token-a-token) para RAG e geral."""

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

    def stream_text(
        self,
        *,
        text: str | None = None,
        query: str | None = None,
        docs: list[dict[str, Any]] | None = None,
        history: list[AnyMessage] | None = None,
    ) -> Any: ...


class EmbeddingPort(Protocol):
    """Gera vetores normalizados para busca semântica (ex.: Amazon Titan Embeddings v2)."""

    def embed(self, text: str) -> list[float]: ...


class GuardrailPort(Protocol):
    """Valida entrada (PII + Prompt Attack) — Local regex ou Amazon Bedrock Guardrails."""

    def evaluate_input(self, text: str) -> GuardrailVerdict: ...


class AuthVerifierPort(Protocol):
    """Valida Bearer JWT (Cognito JWKS / RS256 ou HS256) e extrai AuthContext seguro."""

    def verify_bearer(self, token: str, *, session_id: str) -> AuthContext: ...


class TelemetryPort(Protocol):
    """Registra eventos de observabilidade de forma NÃO-BLOQUEANTE (sem PII)."""

    def record(self, event: TraceEvent) -> None: ...
