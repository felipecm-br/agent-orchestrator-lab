"""Adapters de saída (Local / AWS)."""

from acme_hub.adapters.aws import BedrockEmbedder, BedrockSynthesizer, DynamoDBCheckpointer
from acme_hub.adapters.local import LocalSynthesizer

__all__ = [
    "BedrockEmbedder",
    "BedrockSynthesizer",
    "DynamoDBCheckpointer",
    "LocalSynthesizer",
]
