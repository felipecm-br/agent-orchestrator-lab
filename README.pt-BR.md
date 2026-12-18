# Agent Orchestrator Lab

[English](README.md) | **Português (BR)**

Repositório prático de **Engenharia de IA Generativa e Orquestração Multiagente**, documentando a evolução de uma PoC serverless na AWS (`lambda_function.py`) para uma arquitetura hexagonal de produção com **LangGraph**, **Controle de Memória Seguro**, **Guardrails**, **OPA (ABAC Multi-Tenant)**, **RAG Híbrido com Pre-Filtering**, **Human-in-the-Loop (`interrupt`)** e **MCP (`MCPServer` SDK v2)**.

## Visão Geral da Arquitetura (v2 — Hexagonal Dual-Mode)

```mermaid
flowchart TB
    subgraph Clients["Clientes & Consumidores"]
        HTTP["Cliente Web / API\n(HTTP + Streaming SSE)"]
        MCPClient["Host MCP / IDE\n(stdio / Streamable HTTP)"]
    end

    subgraph Inbound["Inbound Adapters (acme_hub)"]
        API["FastAPI API (api.py)\n/v1/chat · /v1/chat/resume · /healthz · /readyz"]
        Auth["Verificador Auth (auth.py)\nCognito JWKS RS256 / HS256 -> AuthContext"]
        MCP["MCPServer SDK v2 (mcp_server.py)\nTools · Resources · Prompts"]
    end

    subgraph Graph["Orquestrador LangGraph (graph.py · StateGraph)"]
        Guard["guardrail_input\nRedação de PII + Prompt Injection"]
        Policy["policy_gate (ABAC fail-closed)\nmember / operator / admin"]
        Router["router\nCascata determinística (0 tokens)"]
        RAG["docs_rag\nRAG Híbrido + trim_messages_safely"]
        Tickets["tickets\nConsulta isolada por tenant"]
        Refund["billing_refund (write)\nrole admin + HITL interrupt()"]
        General["general\nSíntese conversacional"]
        Blocked["blocked\nBloqueio seguro de política"]
    end

    subgraph Core["Núcleo de Domínio Hexagonal"]
        Domain["domain.py & retrieval.py\nPre-Filter (tenant_id, domain, owner_id)\nBM25 + Vetor Denso + RRF (k=60)"]
    end

    subgraph Outbound["Outbound Adapters (ACME_MODE=local | aws)"]
        Local["Modo Local ($0 Offline)\nMemorySaver · LocalSynthesizer\nLocalHashEmbedder · LocalGuardrail"]
        AWS["Modo AWS (Produção)\nAmazon Bedrock (Nova Micro + Titan v2 + Guardrails)\nDynamoDBCheckpointer (TTL + PITR)"]
        Telemetry["Telemetria Assíncrona (telemetry.py)\nW3C traceparent -> Langfuse / OTel"]
    end

    HTTP --> API --> Auth --> Guard
    MCPClient --> MCP --> Domain

    Guard --> Policy
    Policy -->|negado| Blocked
    Policy -->|permitido| Router

    Router --> RAG
    Router --> Tickets
    Router --> Refund
    Router --> General

    RAG --> Domain
    Tickets --> Domain

    Graph -.->|Ports| Local
    Graph -.->|Ports| AWS
    API -.->|Fila não-bloqueante| Telemetry
```

## Estrutura do Repositório

```text
agent-orchestrator-lab/
├── langgraph-lab/               # v2 Modular Dual-Mode (ACME_MODE=local|aws · ruff + 20 testes pytest)
│   ├── acme_hub/
│   │   ├── config.py            # Settings 12-Factor (local vs AWS Bedrock/DynamoDB)
│   │   ├── ports.py             # Outbound Ports hexagonais (Synthesizer, Embedding, Guardrail, Auth, Telemetry)
│   │   ├── models.py            # Contratos tipados (AuthContext JWT, PolicyDecision, AgentState)
│   │   ├── auth.py              # Verificador criptográfico Bearer JWT (Cognito JWKS RS256 / HS256)
│   │   ├── security.py          # Guardrails (PII + Prompt Injection) + Policy Gate fail-closed
│   │   ├── memory.py            # trim_messages_safely() (protege pares tool_calls/ToolMessage)
│   │   ├── retrieval.py         # HybridRetriever (BM25 + Vetor Denso + RRF k=60 + Pre-Filter)
│   │   ├── domain.py            # Núcleo hexagonal (KB multi-tenant + tickets por tenant)
│   │   ├── telemetry.py         # Propagação W3C traceparent + AsyncTelemetryExporter não-bloqueante
│   │   ├── adapters/            # local.py ($0 offline) e aws.py (Bedrock Converse/Titan/Guardrails + DynamoDBCheckpointer com TTL)
│   │   ├── factory.py           # Composition Root (seleciona runtime local ou aws automaticamente)
│   │   ├── graph.py             # Inbound Adapter LangGraph (3 especialistas + HITL interrupt)
│   │   ├── mcp_server.py        # Inbound Adapter MCP (SDK Python v2 - MCPServer)
│   │   └── api.py               # Inbound Adapter FastAPI (/healthz, /readyz, /v1/chat, /v1/chat/resume, SSE)
│   ├── infra/terraform/         # IaC Terraform (DynamoDB PITR/TTL, Bedrock Guardrail, ECR, IAM least-privilege, AWS Budgets)
│   ├── scripts/aws_setup.sh     # Provisionamento idempotente do DynamoDB (PAY_PER_REQUEST + TTL)
│   ├── Dockerfile               # Imagem multi-stage Python 3.12 + uv pronta para ECS Fargate / App Runner
│   ├── tests/                   # 20 testes automatizados (Grafo, MCP v2, Adapters AWS, FastAPI/SSE, JWT, Guardrails, Golden Evals)
│   └── pyproject.toml
├── lambda_function.py           # v1 Serverless AWS (Bedrock Nova Micro + Titan + DynamoDB + S3 + Langfuse)
├── ingest_kb.py                 # Pipeline de geração de embeddings (Titan v2) e upload no S3
├── test_agent.sh                # Script CLI de teste com Cognito JWT + API Gateway (configurado via env vars)
├── docs/                        # Documentação da stack serverless AWS v1
├── README.md                    # Documentação principal em inglês
└── AGENTS.md                    # Convenções de engenharia, segurança e workflow para agentes
```

## Rodando o Lab v2 Localmente (LangGraph + MCP)

Requisitos: Python 3.11+ e [`uv`](https://docs.astral.sh/uv/). Não exige credenciais AWS nem chaves de LLM.

```bash
cd langgraph-lab
uv run ruff check .
uv run pytest -v
```

Para executar a API HTTP/SSE com FastAPI localmente:

```bash
cd langgraph-lab
uv run uvicorn acme_hub.api:app --reload
```

Para executar o servidor MCP localmente via `stdio`:

```bash
cd langgraph-lab
uv run python -m acme_hub.mcp_server
```

## Pilares Demonstrados na Prática

| Pilar | Implementação em `langgraph-lab/` |
| :--- | :--- |
| **Orquestração** | `StateGraph` tipado (`AgentState` + `add_messages`) no case **Acme Hub (SaaS Helpdesk & Operações Multi-Tenant)** com 3 especialistas (`docs_rag`, `tickets`, `billing_refund`) e fallback seguro de `recursion_limit` |
| **Memória Segura** | Checkpointer isolado por `thread_id` composto (`TENANT#org#USER#id#SESSION#id`) + `trim_messages_safely()` (nunca quebra pares `tool_calls`/`ToolMessage`) |
| **RAG Híbrido Multi-Tenant** | `HybridRetriever` (**BM25 + Embeddings Densos + RRF `k=60`**) com **Pre-Filter (`tenant_id`, `allowed_domains`, `owner_id`)** estritamente antes do Top-K (`LocalHashEmbedder` ou **Amazon Titan v2**) |
| **Segurança Defense-in-Depth** | **Bearer JWT criptográfico (Cognito JWKS RS256 / HS256)** + **Amazon Bedrock Guardrails (`apply_guardrail`)** + Policy Gate *fail-closed* + Prompt Caching (`cachePoint`) |
| **Ações Críticas (HITL)** | `approve_refund` exige role `admin` + `interrupt()` pausando no Checkpointer + retomada via `Command(resume=...)` com `idempotency_key` |
| **MCP (Hexagonal)** | `MCPServer` (SDK v2) expondo `search_workspace_kb`, `get_ticket_status`, `@mcp.resource()` e `@mcp.prompt()` sobre exatamente o mesmo núcleo de domínio |
| **Observabilidade, Evals & IaC** | **W3C `traceparent` + `AsyncTelemetryExporter`** (não-bloqueante), **Golden Eval Suite (20 testes `pytest`)**, `Dockerfile` e **Terraform** (DynamoDB PITR/TTL, Guardrail, IAM *least privilege*, AWS Budgets) |

## Evolução v1 (AWS Serverless)

A implementação original serverless (API Gateway HTTP v2 + Cognito JWT + Lambda Python + Bedrock + DynamoDB + S3 + Langfuse) está preservada na raiz e documentada em:
- [docs/arquitetura-e-fluxo.md](docs/arquitetura-e-fluxo.md)
- [docs/passo-a-passo.md](docs/passo-a-passo.md)
