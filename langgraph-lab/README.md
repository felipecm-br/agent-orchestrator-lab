# Acme Hub — LangGraph, MCP SDK v2 & Dual Mode (`local` | `aws`)

Pacote Python modular (`acme_hub/`) com **Arquitetura Hexagonal real** suportando dois modos via variável de ambiente `ACME_MODE`:
- **`ACME_MODE=local` (padrão):** 100% offline/gratuito (`MemorySaver` + `LocalSynthesizer`) — roda `ruff` + 13 testes `pytest` em ~1s.
- **`ACME_MODE=aws`:** conecta em **Amazon Bedrock** (`amazon.nova-micro-v1:0` + `amazon.titan-embed-text-v2:0`) e **Amazon DynamoDB** (`DynamoDBCheckpointer` Single-Table com TTL nativo para LGPD e persistência real de `interrupt()` HITL).

## Estrutura Modular

```text
langgraph-lab/
├── acme_hub/
│   ├── config.py          # Settings 12-Factor (ACME_MODE=local|aws, AWS_REGION, DYNAMODB_TABLE, TTL)
│   ├── ports.py           # Outbound Ports (SynthesizerPort, EmbeddingPort)
│   ├── models.py          # AuthContext (JWT), PolicyDecision, AgentState
│   ├── security.py        # Input Guardrails (PII + Injection) + Policy Gate fail-closed
│   ├── memory.py          # trim_messages_safely()
│   ├── domain.py          # Núcleo hexagonal (Pre-Filter RAG + Tickets por tenant)
│   ├── adapters/
│   │   ├── local.py       # LocalSynthesizer (determinístico, 0 custo)
│   │   └── aws.py         # BedrockSynthesizer, BedrockEmbedder e DynamoDBCheckpointer (TTL)
│   ├── factory.py         # Composition Root: build_runtime(settings)
│   ├── graph.py           # Inbound Adapter LangGraph (StateGraph + HITL interrupt)
│   ├── mcp_server.py      # Inbound Adapter MCP (SDK Python v2 — stdio ou streamable-http)
│   └── api.py             # Inbound Adapter HTTP FastAPI (/healthz, /readyz, /v1/chat, /v1/chat/resume, /v1/chat/stream SSE)
├── scripts/
│   └── aws_setup.sh       # Provisiona tabela DynamoDB (PAY_PER_REQUEST + TTL) de forma idempotente
├── tests/                 # 13 testes automatizados (Grafo, MCP v2, Adapters AWS e FastAPI/SSE)
├── Dockerfile             # Multi-stage Python 3.12 + uv pronto para ECS Fargate / App Runner
└── .env.example
```

## 1. Rodar Localmente (CI / Zero Custo)

```bash
cd langgraph-lab
uv run ruff check .
uv run pytest -v

# Subir API HTTP + SSE no modo local:
uv run uvicorn acme_hub.api:app --reload
```

## 2. Ativar o Modo AWS (`ACME_MODE=aws`)

1. Configure suas credenciais AWS:
   ```bash
   aws login   # ou export AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY / AWS_REGION=us-east-1
   ```
2. Provisione a tabela DynamoDB (`PAY_PER_REQUEST` + TTL nativo):
   ```bash
   ./scripts/aws_setup.sh
   ```
3. Suba a API apontando para Bedrock + DynamoDB:
   ```bash
   ACME_MODE=aws AWS_REGION=us-east-1 uv run uvicorn acme_hub.api:app --reload
   ```
4. Teste via `curl` (ou Docker `docker build -t acme-hub . && docker run -p 8000:8000 -e ACME_MODE=aws ...`):
   ```bash
   curl -s http://localhost:8000/readyz
   curl -s -X POST http://localhost:8000/v1/chat \
     -H "Content-Type: application/json" \
     -H "X-Tenant-Id: org-alpha" -H "X-User-Id: user-carol" -H "X-User-Roles: admin" \
     -d '{"session_id":"sess-aws-1","prompt":"Qual a regra do contrato CONT-2026-88?"}'
   ```
