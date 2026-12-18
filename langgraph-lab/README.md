# Acme Hub — LangGraph, RAG Híbrido, Bedrock Guardrails, JWT, MCP v2 & Terraform

Pacote Python modular (`acme_hub/`) com **Arquitetura Hexagonal SOTA** suportando `ACME_MODE=local` (grátis/CI) e `ACME_MODE=aws` (produção AWS):
- **RAG Híbrido Real (`retrieval.py`):** **BM25 + Dense Vector (`LocalHashEmbedder` ou Amazon Titan Embeddings v2) + RRF (`k=60`)** aplicando **Pre-Filter (`tenant_id` + `allowed_domains` + `owner_id`)** estritamente *antes* do Top-K.
- **Segurança SOTA (`auth.py`, `adapters/aws.py`):** validação criptográfica de **Bearer JWT (Cognito JWKS RS256 / HS256)** + **Amazon Bedrock Guardrails (`apply_guardrail`)** + Prompt Caching (`cachePoint`) + HITL (`interrupt()` + `idempotency_key`).
- **Observabilidade Não-Bloqueante (`telemetry.py`):** propagação de **W3C `traceparent` → `X-Trace-Id`** + fila assíncrona em background (nunca bloqueia HTTP 200).
- **Persistência AWS (`DynamoDBCheckpointer`):** Single-Table (`pk`, `sk`, TTL nativo LGPD, zero `Scan`) persistindo multi-turno e retomada de `interrupt()` HITL entre reinícios.
- **IaC + Qualidade (`infra/terraform/`, `tests/`):** Terraform (DynamoDB PITR/TTL, Bedrock Guardrail, ECR, IAM *least privilege* sem `dynamodb:Scan`, AWS Budgets `$5/mês`), `Dockerfile`, `ruff` e **17 testes (incluindo Golden Eval Suite)** rodando em `<1s`.

## Estrutura Modular

```text
langgraph-lab/
├── acme_hub/
│   ├── config.py          # Settings 12-Factor (ACME_MODE, ACME_AUTH_MODE, Bedrock, Cognito, OTel)
│   ├── ports.py           # Outbound Ports (Synthesizer, Embedding, Guardrail, AuthVerifier, Telemetry)
│   ├── models.py          # AuthContext (JWT), PolicyDecision, AgentState
│   ├── auth.py            # JWTAuthVerifier (Cognito JWKS RS256 ou HS256)
│   ├── security.py        # PII redaction, Prompt Injection, Policy Gate fail-closed
│   ├── memory.py          # trim_messages_safely()
│   ├── retrieval.py       # HybridRetriever (BM25 + Dense Vector + RRF + Pre-Filter)
│   ├── domain.py          # Núcleo hexagonal (KB Híbrida + Tickets por tenant)
│   ├── telemetry.py       # W3C traceparent + AsyncTelemetryExporter não-bloqueante
│   ├── adapters/
│   │   ├── local.py       # LocalGuardrail + LocalSynthesizer (0 custo)
│   │   └── aws.py         # BedrockSynthesizer (+cachePoint), BedrockEmbedder, BedrockGuardrailAdapter, DynamoDBCheckpointer
│   ├── factory.py         # Composition Root: build_runtime(settings)
│   ├── graph.py           # Inbound Adapter LangGraph (StateGraph + HITL interrupt)
│   ├── mcp_server.py      # Inbound Adapter MCP (SDK Python v2 — stdio ou streamable-http)
│   └── api.py             # Inbound Adapter FastAPI (/healthz, /readyz, /v1/chat, /v1/chat/resume, SSE)
├── infra/terraform/       # DynamoDB (PITR + TTL), Bedrock Guardrail, ECR, IAM least-privilege, AWS Budgets
├── scripts/aws_setup.sh   # Provisionamento rápido de DynamoDB via AWS CLI
├── tests/                 # 17 testes (Grafo, MCP v2, AWS Adapters, FastAPI/SSE, JWT, Guardrails, Golden Evals)
├── Dockerfile
└── .env.example
```

## Comandos Rápidos

```bash
cd langgraph-lab
uv run ruff check .
uv run pytest -v

# API Local (headers de dev):
uv run uvicorn acme_hub.api:app --reload

# API Modo AWS + JWT (após `aws configure` e `terraform apply` ou `./scripts/aws_setup.sh`):
ACME_MODE=aws ACME_AUTH_MODE=jwt COGNITO_USER_POOL_ID=<pool> BEDROCK_GUARDRAIL_ID=<id> \
  uv run uvicorn acme_hub.api:app --reload
```
