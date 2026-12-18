# Agent Orchestrator Lab

Repositório prático de **Engenharia de IA Generativa e Orquestração Multiagente**, cobrindo a evolução real de uma PoC serverless na AWS (`lambda_function.py`) para uma arquitetura de produção com **LangGraph**, **Controle de Memória Seguro**, **Guardrails**, **OPA (ABAC Multi-Tenant)**, **RAG com Pre-Filtering**, **Human-in-the-Loop (`interrupt`)** e **MCP (`MCPServer` SDK v2)**.

> **Guia teórico, diagramas e Mock Interview (90s):** acompanhe o mini-curso interativo em [`agentic-architecture-guide`](https://github.com/felipecm-br/agentic-architecture-guide).

## Estrutura do Repositório

```text
agent-orchestrator-lab/
├── langgraph-lab/               # v2 Modular Dual-Mode (ACME_MODE=local|aws · ruff + 13 testes pytest)
│   ├── acme_hub/
│   │   ├── config.py            # Settings 12-Factor (local vs AWS Bedrock/DynamoDB)
│   │   ├── ports.py             # Outbound Ports hexagonais (SynthesizerPort, EmbeddingPort)
│   │   ├── models.py            # Contratos tipados (AuthContext JWT, PolicyDecision, AgentState)
│   │   ├── security.py          # Guardrails (PII + Injection) + Policy Gate fail-closed
│   │   ├── memory.py            # trim_messages_safely() (protege pares tool_calls/ToolMessage)
│   │   ├── domain.py            # Domínio hexagonal (Pre-Filter RAG + Tickets por tenant)
│   │   ├── adapters/            # local.py (0 custo) e aws.py (Bedrock Converse/Titan + DynamoDBCheckpointer com TTL)
│   │   ├── factory.py           # Composition Root (seleciona local ou aws automaticamente)
│   │   ├── graph.py             # Inbound Adapter LangGraph (3 especialistas + HITL interrupt)
│   │   ├── mcp_server.py        # Inbound Adapter MCP (SDK Python v2 - MCPServer)
│   │   └── api.py               # Inbound Adapter FastAPI (/healthz, /readyz, /v1/chat, /v1/chat/resume, SSE)
│   ├── scripts/aws_setup.sh     # Provisiona DynamoDB (PAY_PER_REQUEST + TTL) de forma idempotente
│   ├── Dockerfile               # Multi-stage Python 3.12 + uv pronto para ECS Fargate / App Runner
│   ├── tests/                   # 13 testes automatizados (Grafo, MCP v2, Adapters AWS e FastAPI/SSE)
│   └── pyproject.toml
├── lambda_function.py           # v1 Serverless AWS (Bedrock Nova Micro + Titan + DynamoDB + S3 + Langfuse)
├── ingest_kb.py                 # Pipeline de geração de embeddings (Titan v2) e upload no S3
├── test_agent.sh                # Script CLI de teste com Cognito JWT + API Gateway
├── docs/                        # Documentação da stack serverless AWS
└── AGENTS.md                    # Convenções de engenharia, segurança e workflow para agentes
```

## Rodando o Lab v2 Localmente (LangGraph + MCP)

Requisitos: Python 3.11+ e [`uv`](https://docs.astral.sh/uv/). Não exige credenciais AWS nem chaves de LLM.

```bash
cd langgraph-lab
uv run ruff check .
uv run pytest -v
```

Para executar o servidor MCP localmente via `stdio`:

```bash
cd langgraph-lab
uv run python -m acme_hub.mcp_server
```

## Pilares Demonstrados na Prática

| Pilar | Implementação em `langgraph-lab/` |
| :--- | :--- |
| **Orquestração** | `StateGraph` tipado (`AgentState` + `add_messages`) no case **Acme Hub (SaaS Helpdesk & Operações)** com 3 especialistas (`docs_rag`, `tickets`, `billing_refund`) e `recursion_limit` |
| **Memória Segura** | Checkpointer isolado por `thread_id` composto (`TENANT#org#USER#id#SESSION#id`) + `trim_messages_safely()` (nunca quebra par `tool_calls`/`ToolMessage`) |
| **RAG Híbrido Multi-Tenant** | `HybridRetriever` (**BM25 + Embeddings + RRF `k=60`**) com **Pre-Filter (`tenant_id`, `allowed_domains`, `owner_id`)** antes do Top-K (`LocalHashEmbedder` ou **Amazon Titan v2**) |
| **Segurança SOTA** | **Bearer JWT criptográfico (Cognito JWKS RS256 / HS256)** + **Amazon Bedrock Guardrails (`apply_guardrail`)** + Policy Gate *fail-closed* + Prompt Caching (`cachePoint`) |
| **Ações Críticas (HITL)** | `approve_refund` exige role `admin` + `interrupt()` pausando no Checkpointer + retomada via `Command(resume=...)` com `idempotency_key` |
| **MCP (Hexagonal)** | `MCPServer` (SDK v2) expondo `search_workspace_kb`, `get_ticket_status`, `@mcp.resource()` e `@mcp.prompt()` sobre a mesma lógica de domínio |
| **Observabilidade, Evals & IaC** | **W3C `traceparent` + `AsyncTelemetryExporter`** (não-bloqueante), **Golden Eval Suite (17 testes `pytest`)**, `Dockerfile` e **Terraform** (DynamoDB PITR/TTL, Guardrail, IAM *least privilege*, AWS Budgets) |

## Evolução v1 (AWS Serverless)

A implementação original (API Gateway HTTP v2 + Cognito JWT + Lambda Python + Bedrock + DynamoDB + S3 + Langfuse) está preservada na raiz e documentada em:
- [docs/arquitetura-e-fluxo.md](docs/arquitetura-e-fluxo.md)
- [docs/passo-a-passo.md](docs/passo-a-passo.md)
