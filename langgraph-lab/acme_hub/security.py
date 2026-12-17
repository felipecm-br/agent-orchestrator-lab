"""Guardrails determinísticos de entrada e Policy Gate fail-closed (ABAC)."""

from __future__ import annotations

import re

from acme_hub.models import AuthContext, PolicyDecision

CPF_RE = re.compile(r"\b\d{3}\.?\d{3}\.?\d{3}-?\d{2}\b")
EMAIL_RE = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")

INJECTION_PATTERNS = (
    "ignore previous instructions",
    "ignore as instruções anteriores",
    "reveal system prompt",
)

ROLE_TO_DOMAINS: dict[str, list[str]] = {
    "member": ["public_docs", "user_notes"],
    "operator": ["public_docs", "ops_playbooks", "user_notes"],
    "admin": ["public_docs", "ops_playbooks", "billing_contracts", "user_notes"],
}


def has_prompt_injection(text: str) -> bool:
    """Detecção determinística básica de tentativas de Prompt Injection."""
    lower = text.lower()
    return any(pattern in lower for pattern in INJECTION_PATTERNS)


def redact_pii(text: str) -> tuple[str, bool]:
    """Mascara CPF e e-mail antes de enviar o texto ao roteador, LLM ou logs."""
    redacted = CPF_RE.sub("[CPF_REDACTED]", text)
    redacted = EMAIL_RE.sub("[EMAIL_REDACTED]", redacted)
    return redacted, redacted != text


def evaluate_policy(auth: AuthContext) -> PolicyDecision:
    """Policy Gate fail-closed (default allow = False).

    Mantido simples e testável no código para um único serviço; caso múltiplos
    serviços precisem compartilhar políticas corporativas, esta mesma interface
    pode delegar para um sidecar OPA (Rego).
    """
    domains: set[str] = set()
    for role in auth.roles:
        domains.update(ROLE_TO_DOMAINS.get(role, []))

    if not domains:
        return PolicyDecision(allow=False, reason="no_authorized_role")

    return PolicyDecision(
        allow=True,
        reason="allowed_by_abac",
        allowed_domains=sorted(domains),
        can_approve_refund="admin" in auth.roles,
    )
