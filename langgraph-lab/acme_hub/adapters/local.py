"""Adapters Locais determinísticos (0 custo, sem rede — padrão para CI e estudo)."""

from __future__ import annotations

from typing import Any

from langchain_core.messages import AnyMessage, HumanMessage

from acme_hub.ports import GuardrailVerdict
from acme_hub.security import has_prompt_injection, redact_pii


class LocalGuardrail:
    """Guardrail determinístico local (PII regex + detecção básica de Prompt Injection)."""

    def evaluate_input(self, text: str) -> GuardrailVerdict:
        if has_prompt_injection(text):
            return GuardrailVerdict(
                allowed=False,
                sanitized_text="",
                pii_redacted=False,
                blocked_reason="prompt_injection_detected",
                source="local",
            )
        sanitized, changed = redact_pii(text)
        return GuardrailVerdict(
            allowed=True,
            sanitized_text=sanitized,
            pii_redacted=changed,
            blocked_reason=None,
            source="local",
        )


class LocalSynthesizer:
    """Implementação determinística de SynthesizerPort para testes rápidos e modo offline."""

    def synthesize_rag(
        self,
        *,
        query: str,
        docs: list[dict[str, Any]],
        history: list[AnyMessage],
        allowed_domains: list[str],
    ) -> str:
        del query
        if not docs:
            return (
                "Não encontrei documentos autorizados para o seu perfil "
                f"(domínios permitidos: {', '.join(allowed_domains)})."
            )
        citations = "; ".join(f"[{d['id']}] {d['title']}: {d['content']}" for d in docs)
        return f"Documentos autorizados ({len(history)} msgs no contexto): {citations}"

    def synthesize_general(
        self,
        *,
        query: str,
        history: list[AnyMessage],
    ) -> str:
        turns = sum(1 for m in history if isinstance(m, HumanMessage))
        return f"Acme Hub pronto! (turno #{turns} na sessão segura). Recebi: '{query}'"

    def stream_text(
        self,
        *,
        text: str | None = None,
        query: str | None = None,
        docs: list[dict[str, Any]] | None = None,
        history: list[AnyMessage] | None = None,
    ):
        """Emite chunks palavra-a-palavra simulando SSE token-a-token sem rede."""
        del query, docs, history
        content = text or ""
        words = content.split(" ")
        for idx, word in enumerate(words):
            suffix = " " if idx < len(words) - 1 else ""
            yield f"{word}{suffix}"
