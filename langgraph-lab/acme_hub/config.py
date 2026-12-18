"""Configuração tipada (12-Factor) para alternar entre MODE=local e MODE=aws."""

from __future__ import annotations

import os
from typing import Literal

from pydantic import BaseModel

RuntimeMode = Literal["local", "aws"]


class Settings(BaseModel):
    mode: RuntimeMode = "local"
    aws_region: str = "us-east-1"
    bedrock_model_id: str = "amazon.nova-micro-v1:0"
    bedrock_embed_model_id: str = "amazon.titan-embed-text-v2:0"
    dynamodb_table: str = "acme_hub_checkpoints"
    checkpoint_ttl_seconds: int = 86400 * 7  # 7 dias (LGPD + custo)
    max_history_messages: int = 6

    @classmethod
    def from_env(cls) -> Settings:
        raw_mode = os.getenv("ACME_MODE", "local").strip().lower()
        mode: RuntimeMode = "aws" if raw_mode == "aws" else "local"
        return cls(
            mode=mode,
            aws_region=os.getenv("AWS_REGION", "us-east-1"),
            bedrock_model_id=os.getenv("BEDROCK_MODEL_ID", "amazon.nova-micro-v1:0"),
            bedrock_embed_model_id=os.getenv(
                "BEDROCK_EMBED_MODEL_ID", "amazon.titan-embed-text-v2:0"
            ),
            dynamodb_table=os.getenv("DYNAMODB_TABLE", "acme_hub_checkpoints"),
            checkpoint_ttl_seconds=int(
                os.getenv("CHECKPOINT_TTL_SECONDS", str(86400 * 7))
            ),
            max_history_messages=int(os.getenv("MAX_HISTORY_MESSAGES", "6")),
        )
