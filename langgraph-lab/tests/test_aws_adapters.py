"""Testes de contrato dos adapters AWS (Bedrock Converse/Titan + DynamoDB Checkpointer).

Usam stubs fiéis de boto3 para provar 100% do fluxo (incluindo HITL persistido
em DynamoDB e TTL) sem precisar de credenciais AWS nem gerar custo no CI.
"""

from __future__ import annotations

import io
import json
from typing import Any

from langchain_core.messages import HumanMessage
from langgraph.types import Command

from acme_hub import AuthContext, Settings, build_runtime, make_config
from acme_hub.adapters.aws import (
    STATIC_SYSTEM_PROMPT,
    BedrockEmbedder,
    BedrockSynthesizer,
)


class FakeDynamoTable:
    """Stub em memória que implementa get_item, put_item e query (begins_with + sort)."""

    def __init__(self) -> None:
        self.items: dict[tuple[str, str], dict[str, Any]] = {}

    def put_item(self, Item: dict[str, Any]) -> dict[str, Any]:
        self.items[(Item["pk"], Item["sk"])] = dict(Item)
        return {"ResponseMetadata": {"HTTPStatusCode": 200}}

    def get_item(self, Key: dict[str, str]) -> dict[str, Any]:
        item = self.items.get((Key["pk"], Key["sk"]))
        return {"Item": dict(item)} if item else {}

    def query(
        self,
        *,
        KeyConditionExpression: Any,
        ScanIndexForward: bool = True,
        Limit: int | None = None,
    ) -> dict[str, Any]:
        # Extrai pk e prefixo do KeyConditionExpression do boto3
        expr = KeyConditionExpression.get_expression()
        left, right = expr["values"]
        pk_value = left.get_expression()["values"][1]
        sk_prefix = right.get_expression()["values"][1]

        matched = [
            dict(item)
            for (pk, sk), item in self.items.items()
            if pk == pk_value and sk.startswith(sk_prefix)
        ]
        matched.sort(key=lambda item: item["sk"], reverse=not ScanIndexForward)
        if Limit is not None:
            matched = matched[:Limit]
        return {"Items": matched}


class FakeBedrockClient:
    """Stub para bedrock-runtime (converse e invoke_model)."""

    def __init__(self) -> None:
        self.converse_calls: list[dict[str, Any]] = []
        self.embed_calls: list[dict[str, Any]] = []

    def converse(self, **kwargs: Any) -> dict[str, Any]:
        self.converse_calls.append(kwargs)
        last_user = kwargs["messages"][-1]["content"][0]["text"]
        return {
            "output": {
                "message": {
                    "role": "assistant",
                    "content": [{"text": f"[Bedrock Nova] Resposta baseada em: {last_user[:60]}"}],
                }
            }
        }

    def converse_stream(self, **kwargs: Any) -> dict[str, Any]:
        self.converse_calls.append(kwargs)
        return {
            "stream": [
                {"contentBlockDelta": {"delta": {"text": "Token 1 "}}},
                {"contentBlockDelta": {"delta": {"text": "Token 2"}}},
            ]
        }

    def invoke_model(self, **kwargs: Any) -> dict[str, Any]:
        self.embed_calls.append(kwargs)
        body = json.dumps({"embedding": [0.5, 0.5, 0.5, 0.5]}).encode("utf-8")
        return {"body": io.BytesIO(body)}


def test_bedrock_synthesizer_and_embedder_contracts():
    fake_bedrock = FakeBedrockClient()
    synth = BedrockSynthesizer(model_id="amazon.nova-micro-v1:0", bedrock_client=fake_bedrock)

    # Sem docs autorizados -> não gasta chamada paga ao Bedrock!
    no_docs_reply = synth.synthesize_rag(
        query="contrato",
        docs=[],
        history=[HumanMessage(content="contrato")],
        allowed_domains=["public_docs"],
    )
    assert "Não encontrei documentos" in no_docs_reply
    assert len(fake_bedrock.converse_calls) == 0

    # Com docs autorizados -> chama Converse com system prompt estático no topo
    reply = synth.synthesize_rag(
        query="erro ERR-104",
        docs=[
            {
                "id": "doc-pub-01",
                "domain": "public_docs",
                "title": "Guia de Erros",
                "content": "ERR-104 = token expirado.",
            }
        ],
        history=[HumanMessage(content="erro ERR-104")],
        allowed_domains=["public_docs"],
    )
    assert reply.startswith("[Bedrock Nova]")
    assert fake_bedrock.converse_calls[0]["system"][0]["text"] == STATIC_SYSTEM_PROMPT
    assert fake_bedrock.converse_calls[0]["system"][1] == {"cachePoint": {"type": "default"}}

    embedder = BedrockEmbedder(bedrock_client=fake_bedrock)
    vec = embedder.embed("ERR-104")
    assert vec == [0.5, 0.5, 0.5, 0.5]

    streamed = list(synth.stream_text(query="erro ERR-104"))
    assert streamed == ["Token 1 ", "Token 2"]


def test_aws_mode_dynamodb_checkpointer_persists_multiturn_and_hitl():
    fake_table = FakeDynamoTable()
    fake_bedrock = FakeBedrockClient()
    runtime = build_runtime(
        Settings(mode="aws", dynamodb_table="acme_hub_checkpoints"),
        bedrock_client=fake_bedrock,
        dynamodb_table=fake_table,
    )
    app = runtime.orchestrator

    admin = AuthContext(
        tenant_id="org-alpha",
        user_id="user-carol",
        session_id="sess-aws-01",
        roles=["admin"],
    )
    cfg = make_config(admin)

    # 1. Turno RAG usando Bedrock + persistindo checkpoint no DynamoDB com TTL
    r1 = app.invoke(
        {
            "messages": [HumanMessage(content="Qual a regra do contrato CONT-2026-88?")],
            "auth": admin.model_dump(),
            "audit_trail": [],
        },
        config=cfg,
    )
    assert r1["messages"][-1].content.startswith("[Bedrock Nova]")
    assert any(
        pk == admin.thread_id and sk.startswith("CHK#") and "ttl" in item
        for (pk, sk), item in fake_table.items.items()
    )

    # 2. Ação crítica dispara interrupt() persistido em WRT# no DynamoDB
    paused = app.invoke(
        {
            "messages": [HumanMessage(content="Quero aprovar reembolso de R$ 900")],
            "auth": admin.model_dump(),
            "audit_trail": [],
        },
        config=cfg,
    )
    assert "__interrupt__" in paused
    assert any(sk.startswith("WRT#") for (_, sk) in fake_table.items)

    # 3. Retomada HITL em nova instância de runtime lendo o mesmo DynamoDB!
    restarted_runtime = build_runtime(
        Settings(mode="aws", dynamodb_table="acme_hub_checkpoints"),
        bedrock_client=fake_bedrock,
        dynamodb_table=fake_table,
    )
    resumed = restarted_runtime.orchestrator.invoke(
        Command(resume={"approved": True}),
        config=cfg,
    )
    assert "Reembolso aprovado e executado" in resumed["messages"][-1].content
