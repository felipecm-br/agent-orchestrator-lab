"""Adapters de saída (Local / AWS)."""

from acme_hub.adapters.aws import (
    BedrockEmbedder,
    BedrockGuardrailAdapter,
    BedrockSynthesizer,
    DynamoDBCheckpointer,
)
from acme_hub.adapters.local import LocalGuardrail, LocalSynthesizer

__all__ = [
    "BedrockEmbedder",
    "BedrockGuardrailAdapter",
    "BedrockSynthesizer",
    "DynamoDBCheckpointer",
    "LocalGuardrail",
    "LocalSynthesizer",
]
