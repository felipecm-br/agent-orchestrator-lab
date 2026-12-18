"""Composition Root — seleciona automaticamente adapters Local ou AWS via Settings."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from langgraph.checkpoint.memory import MemorySaver

from acme_hub.adapters.aws import (
    BedrockEmbedder,
    BedrockGuardrailAdapter,
    BedrockSynthesizer,
    DynamoDBCheckpointer,
)
from acme_hub.adapters.local import LocalGuardrail, LocalSynthesizer
from acme_hub.auth import JWTAuthVerifier
from acme_hub.config import Settings
from acme_hub.domain import build_retriever
from acme_hub.graph import build_orchestrator
from acme_hub.ports import AuthVerifierPort, GuardrailPort, SynthesizerPort, TelemetryPort
from acme_hub.telemetry import AsyncTelemetryExporter


@dataclass
class RuntimeBundle:
    settings: Settings
    orchestrator: Any
    telemetry: TelemetryPort
    synthesizer: SynthesizerPort
    auth_verifier: AuthVerifierPort | None = None


def build_runtime(
    settings: Settings | None = None,
    *,
    bedrock_client: Any | None = None,
    dynamodb_table: Any | None = None,
    telemetry: TelemetryPort | None = None,
    auth_verifier: AuthVerifierPort | None = None,
) -> RuntimeBundle:
    """Instancia o grafo + adapters `local` (default) ou `aws` (Bedrock + DynamoDB + Guardrails)."""
    cfg = settings or Settings.from_env()
    tel: TelemetryPort = telemetry or AsyncTelemetryExporter()

    verifier: AuthVerifierPort | None = auth_verifier
    if verifier is None and cfg.auth_mode == "jwt":
        verifier = JWTAuthVerifier(
            cognito_region=cfg.aws_region,
            cognito_user_pool_id=cfg.cognito_user_pool_id,
            audience=cfg.cognito_app_client_id,
            hs256_secret=cfg.jwt_hs256_secret,
        )

    if cfg.mode == "aws":
        checkpointer = DynamoDBCheckpointer(
            table_name=cfg.dynamodb_table,
            region_name=cfg.aws_region,
            ttl_seconds=cfg.checkpoint_ttl_seconds,
            table=dynamodb_table,
        )
        synthesizer = BedrockSynthesizer(
            model_id=cfg.bedrock_model_id,
            region_name=cfg.aws_region,
            enable_prompt_cache=cfg.enable_prompt_cache,
            bedrock_client=bedrock_client,
        )
        embedder = BedrockEmbedder(
            model_id=cfg.bedrock_embed_model_id,
            region_name=cfg.aws_region,
            bedrock_client=bedrock_client,
        )
        retriever = build_retriever(embedder=embedder)
        guardrail: GuardrailPort = (
            BedrockGuardrailAdapter(
                guardrail_id=cfg.bedrock_guardrail_id,
                guardrail_version=cfg.bedrock_guardrail_version,
                region_name=cfg.aws_region,
                bedrock_client=bedrock_client,
            )
            if cfg.bedrock_guardrail_id
            else LocalGuardrail()
        )
    else:
        checkpointer = MemorySaver()
        synthesizer = LocalSynthesizer()
        retriever = build_retriever()
        guardrail = LocalGuardrail()

    orchestrator = build_orchestrator(
        checkpointer=checkpointer,
        synthesizer=synthesizer,
        guardrail=guardrail,
        retriever=retriever,
        max_history_messages=cfg.max_history_messages,
    )
    return RuntimeBundle(
        settings=cfg,
        orchestrator=orchestrator,
        telemetry=tel,
        synthesizer=synthesizer,
        auth_verifier=verifier,
    )
