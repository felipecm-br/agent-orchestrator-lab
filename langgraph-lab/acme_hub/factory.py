"""Composition Root — seleciona automaticamente adapters Local ou AWS via Settings."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from langgraph.checkpoint.memory import MemorySaver

from acme_hub.adapters.aws import BedrockSynthesizer, DynamoDBCheckpointer
from acme_hub.adapters.local import LocalSynthesizer
from acme_hub.config import Settings
from acme_hub.graph import build_orchestrator


@dataclass
class RuntimeBundle:
    settings: Settings
    orchestrator: Any


def build_runtime(
    settings: Settings | None = None,
    *,
    bedrock_client: Any | None = None,
    dynamodb_table: Any | None = None,
) -> RuntimeBundle:
    """Instancia o grafo com adapters `local` (default) ou `aws` (Bedrock + DynamoDB)."""
    cfg = settings or Settings.from_env()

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
            bedrock_client=bedrock_client,
        )
    else:
        checkpointer = MemorySaver()
        synthesizer = LocalSynthesizer()

    orchestrator = build_orchestrator(
        checkpointer=checkpointer,
        synthesizer=synthesizer,
        max_history_messages=cfg.max_history_messages,
    )
    return RuntimeBundle(settings=cfg, orchestrator=orchestrator)
