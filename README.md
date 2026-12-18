# Agent Orchestrator Lab

**English** | [Português (BR)](README.pt-BR.md)

Hands-on repository for **Generative AI Engineering & Multi-Agent Orchestration**, documenting the evolution from a serverless AWS proof of concept (`lambda_function.py`) to a production-grade hexagonal architecture with **LangGraph**, **Safe Memory Management**, **Guardrails**, **OPA (Multi-Tenant ABAC)**, **Hybrid RAG with Pre-Filtering**, **Human-in-the-Loop (`interrupt`)**, and **MCP (`MCPServer` SDK v2)**.

## Architecture Overview (v2 — Hexagonal Dual-Mode)

```mermaid
flowchart TB
    subgraph Clients["Clients & Consumers"]
        HTTP["Web / API Client\n(HTTP + SSE Streaming)"]
        MCPClient["MCP Host / IDE\n(stdio / Streamable HTTP)"]
    end

    subgraph Inbound["Inbound Adapters (acme_hub)"]
        API["FastAPI API (api.py)\n/v1/chat · /v1/chat/resume · /healthz · /readyz"]
        Auth["Auth Verifier (auth.py)\nCognito JWKS RS256 / HS256 -> AuthContext"]
        MCP["MCPServer SDK v2 (mcp_server.py)\nTools · Resources · Prompts"]
    end

    subgraph Graph["LangGraph Orchestrator (graph.py · StateGraph)"]
        Guard["guardrail_input\nPII Redaction + Prompt Injection"]
        Policy["policy_gate (fail-closed ABAC)\nmember / operator / admin"]
        Router["router\nDeterministic 0-token cascade"]
        RAG["docs_rag\nHybrid RAG + trim_messages_safely"]
        Tickets["tickets\nTenant-scoped lookup"]
        Refund["billing_refund (write)\nadmin role + HITL interrupt()"]
        General["general\nConversational synthesis"]
        Blocked["blocked\nSafe policy denial"]
    end

    subgraph Core["Hexagonal Domain Core"]
        Domain["domain.py & retrieval.py\nPre-Filter (tenant_id, domain, owner_id)\nBM25 + Dense Vector + RRF (k=60)"]
    end

    subgraph Outbound["Outbound Adapters (ACME_MODE=local | aws)"]
        Local["Local Mode ($0 Offline)\nMemorySaver · LocalSynthesizer\nLocalHashEmbedder · LocalGuardrail"]
        AWS["AWS Mode (Production)\nAmazon Bedrock (Nova Micro + Titan v2 + Guardrails)\nDynamoDBCheckpointer (TTL + PITR)"]
        Telemetry["Async Telemetry (telemetry.py)\nW3C traceparent -> Langfuse / OTel"]
    end

    HTTP --> API --> Auth --> Guard
    MCPClient --> MCP --> Domain

    Guard --> Policy
    Policy -->|denied| Blocked
    Policy -->|allowed| Router

    Router --> RAG
    Router --> Tickets
    Router --> Refund
    Router --> General

    RAG --> Domain
    Tickets --> Domain

    Graph -.->|Ports| Local
    Graph -.->|Ports| AWS
    API -.->|Non-blocking queue| Telemetry
```

## Repository Structure

```text
agent-orchestrator-lab/
├── langgraph-lab/               # v2 Modular Dual-Mode (ACME_MODE=local|aws · ruff + 20 pytest tests)
│   ├── acme_hub/
│   │   ├── config.py            # 12-Factor settings (local vs AWS Bedrock/DynamoDB)
│   │   ├── ports.py             # Hexagonal outbound ports (Synthesizer, Embedding, Guardrail, Auth, Telemetry)
│   │   ├── models.py            # Typed contracts (AuthContext JWT, PolicyDecision, AgentState)
│   │   ├── auth.py              # Cryptographic Bearer JWT verifier (Cognito JWKS RS256 / HS256)
│   │   ├── security.py          # Guardrails (PII + Prompt Injection) + fail-closed Policy Gate
│   │   ├── memory.py            # trim_messages_safely() (preserves tool_calls/ToolMessage pairs)
│   │   ├── retrieval.py         # HybridRetriever (BM25 + Dense Vector + RRF k=60 + Pre-Filter)
│   │   ├── domain.py            # Hexagonal domain core (multi-tenant KB + scoped tickets)
│   │   ├── telemetry.py         # W3C traceparent propagation + non-blocking AsyncTelemetryExporter
│   │   ├── adapters/            # local.py ($0 offline) and aws.py (Bedrock Converse/Titan/Guardrails + DynamoDBCheckpointer w/ TTL)
│   │   ├── factory.py           # Composition root (selects local or aws runtime automatically)
│   │   ├── graph.py             # LangGraph inbound adapter (3 specialists + HITL interrupt)
│   │   ├── mcp_server.py        # MCP inbound adapter (Python SDK v2 - MCPServer)
│   │   └── api.py               # FastAPI inbound adapter (/healthz, /readyz, /v1/chat, /v1/chat/resume, SSE)
│   ├── infra/terraform/         # Terraform IaC (DynamoDB PITR/TTL, Bedrock Guardrail, ECR, least-privilege IAM, AWS Budgets)
│   ├── scripts/aws_setup.sh     # Idempotent DynamoDB provisioning (PAY_PER_REQUEST + TTL)
│   ├── Dockerfile               # Multi-stage Python 3.12 + uv image for ECS Fargate / App Runner
│   ├── tests/                   # 20 automated tests (Graph, MCP v2, AWS adapters, FastAPI/SSE, JWT, Guardrails, Golden Evals)
│   └── pyproject.toml
├── lambda_function.py           # v1 Serverless AWS (Bedrock Nova Micro + Titan + DynamoDB + S3 + Langfuse)
├── ingest_kb.py                 # Embedding pipeline (Titan v2) and S3 knowledge base upload
├── test_agent.sh                # CLI test script using Cognito JWT + API Gateway (env-var configured)
├── docs/                        # Documentation for the v1 serverless AWS stack
├── README.pt-BR.md              # Optional documentation in Brazilian Portuguese
└── AGENTS.md                    # Engineering, security, and workflow conventions for agents
```

## Running the v2 Lab Locally (LangGraph + MCP)

Requirements: Python 3.11+ and [`uv`](https://docs.astral.sh/uv/). No AWS credentials or LLM API keys required.

```bash
cd langgraph-lab
uv run ruff check .
uv run pytest -v
```

To run the FastAPI HTTP/SSE server locally:

```bash
cd langgraph-lab
uv run uvicorn acme_hub.api:app --reload
```

To run the MCP server locally over `stdio`:

```bash
cd langgraph-lab
uv run python -m acme_hub.mcp_server
```

## Architecture Pillars Demonstrated

| Pillar | Implementation in `langgraph-lab/` |
| :--- | :--- |
| **Orchestration** | Typed `StateGraph` (`AgentState` + `add_messages`) for **Acme Hub (Multi-Tenant SaaS Helpdesk & Operations)** with 3 specialists (`docs_rag`, `tickets`, `billing_refund`) and `recursion_limit` fallback handling |
| **Safe Memory** | Checkpointer isolated by composite `thread_id` (`TENANT#org#USER#id#SESSION#id`) + `trim_messages_safely()` (never splits `tool_calls`/`ToolMessage` pairs) |
| **Multi-Tenant Hybrid RAG** | `HybridRetriever` (**BM25 + Dense Embeddings + RRF `k=60`**) enforcing **Pre-Filtering (`tenant_id`, `allowed_domains`, `owner_id`)** strictly before Top-K (`LocalHashEmbedder` or **Amazon Titan v2**) |
| **Defense-in-Depth Security** | **Cryptographic Bearer JWT (Cognito JWKS RS256 / HS256)** + **Amazon Bedrock Guardrails (`apply_guardrail`)** + *fail-closed* Policy Gate + Prompt Caching (`cachePoint`) |
| **Critical Actions (HITL)** | `approve_refund` requires `admin` role + `interrupt()` pausing on the Checkpointer + resumption via `Command(resume=...)` with `idempotency_key` |
| **MCP (Hexagonal)** | `MCPServer` (SDK v2) exposing `search_workspace_kb`, `get_ticket_status`, `@mcp.resource()`, and `@mcp.prompt()` over the exact same domain core |
| **Observability, Evals & IaC** | **W3C `traceparent` + `AsyncTelemetryExporter`** (non-blocking), **Golden Eval Suite (20 `pytest` tests)**, `Dockerfile`, and **Terraform** (DynamoDB PITR/TTL, Guardrail, *least-privilege* IAM, AWS Budgets) |

## v1 Evolution (AWS Serverless)

The original serverless implementation (API Gateway HTTP v2 + Cognito JWT + Python Lambda + Bedrock + DynamoDB + S3 + Langfuse) is preserved at the repository root and documented in:
- [docs/arquitetura-e-fluxo.md](docs/arquitetura-e-fluxo.md)
- [docs/passo-a-passo.md](docs/passo-a-passo.md)
