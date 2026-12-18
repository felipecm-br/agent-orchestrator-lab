"""Configuração tipada (12-Factor) para alternar entre MODE=local e MODE=aws."""

from __future__ import annotations

import os
from typing import Literal

from pydantic import BaseModel

RuntimeMode = Literal["local", "aws"]
AuthMode = Literal["dev_headers", "jwt"]


class Settings(BaseModel):
    mode: RuntimeMode = "local"
    aws_region: str = "us-east-1"
    bedrock_model_id: str = "amazon.nova-micro-v1:0"
    bedrock_embed_model_id: str = "amazon.titan-embed-text-v2:0"
    bedrock_guardrail_id: str | None = None
    bedrock_guardrail_version: str = "DRAFT"
    enable_prompt_cache: bool = True
    dynamodb_table: str = "acme_hub_checkpoints"
    checkpoint_ttl_seconds: int = 86400 * 7  # 7 dias (LGPD + custo)
    max_history_messages: int = 6

    # Segurança de borda (JWT / Cognito JWKS vs headers de desenvolvimento)
    auth_mode: AuthMode = "dev_headers"
    cognito_user_pool_id: str | None = None
    cognito_app_client_id: str | None = None
    jwt_hs256_secret: str | None = None

    # Observabilidade assíncrona (Two-Plane: OTel/Datadog + Langfuse)
    otel_service_name: str = "acme-hub-orchestrator"
    langfuse_base_url: str = "https://cloud.langfuse.com"
    langfuse_public_key: str | None = None
    langfuse_secret_key: str | None = None

    @classmethod
    def from_env(cls) -> Settings:
        raw_mode = os.getenv("ACME_MODE", "local").strip().lower()
        mode: RuntimeMode = "aws" if raw_mode == "aws" else "local"

        raw_auth = os.getenv("ACME_AUTH_MODE", "dev_headers").strip().lower()
        auth_mode: AuthMode = "jwt" if raw_auth == "jwt" else "dev_headers"

        return cls(
            mode=mode,
            aws_region=os.getenv("AWS_REGION", "us-east-1"),
            bedrock_model_id=os.getenv("BEDROCK_MODEL_ID", "amazon.nova-micro-v1:0"),
            bedrock_embed_model_id=os.getenv(
                "BEDROCK_EMBED_MODEL_ID", "amazon.titan-embed-text-v2:0"
            ),
            bedrock_guardrail_id=os.getenv("BEDROCK_GUARDRAIL_ID") or None,
            bedrock_guardrail_version=os.getenv("BEDROCK_GUARDRAIL_VERSION", "DRAFT"),
            enable_prompt_cache=os.getenv("BEDROCK_PROMPT_CACHE", "true").lower() == "true",
            dynamodb_table=os.getenv("DYNAMODB_TABLE", "acme_hub_checkpoints"),
            checkpoint_ttl_seconds=int(
                os.getenv("CHECKPOINT_TTL_SECONDS", str(86400 * 7))
            ),
            max_history_messages=int(os.getenv("MAX_HISTORY_MESSAGES", "6")),
            auth_mode=auth_mode,
            cognito_user_pool_id=os.getenv("COGNITO_USER_POOL_ID") or None,
            cognito_app_client_id=os.getenv("COGNITO_APP_CLIENT_ID") or None,
            jwt_hs256_secret=os.getenv("JWT_HS256_SECRET") or None,
            otel_service_name=os.getenv("OTEL_SERVICE_NAME", "acme-hub-orchestrator"),
            langfuse_base_url=os.getenv("LANGFUSE_BASE_URL", "https://cloud.langfuse.com"),
            langfuse_public_key=os.getenv("LANGFUSE_PUBLIC_KEY") or None,
            langfuse_secret_key=os.getenv("LANGFUSE_SECRET_KEY") or None,
        )
