# Agent Orchestrator Lab

Repositório prático de **Engenharia de IA Generativa e Orquestração Multiagente**, cobrindo a evolução real de uma PoC serverless na AWS (`lambda_function.py`) para uma arquitetura de produção com **LangGraph**, **Controle de Memória Seguro**, **Guardrails**, **OPA (ABAC Multi-Tenant)**, **RAG com Pre-Filtering**, **Human-in-the-Loop (`interrupt`)** e **MCP (`MCPServer` SDK v2)**.

> **Guia teórico, diagramas e Mock Interview (90s):** acompanhe o mini-curso interativo em [`agentic-architecture-guide`](https://github.com/felipecm-br/agentic-architecture-guide).

## Estrutura do Repositório

```text
agent-orchestrator-lab/
├── langgraph-lab/               # v2 (Local, zero custo AWS, 100% testado com pytest)
│   ├── orchestrator.py          # StateGraph + Checkpointer + Guardrails + OPA + Pre-Filter + HITL
│   ├── mcp_server.py            # Inbound Adapter MCP (SDK Python v2 - MCPServer)
│   ├── test_orchestrator.py     # Testes de PII, OPA, Pre-Filter, Trimming Seguro e HITL
│   ├── test_mcp_server.py       # Testes de tools/list, input_schema, call_tool, resource e prompt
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
uv run pytest -v
```

Para executar o servidor MCP localmente via `stdio`:

```bash
cd langgraph-lab
uv run python mcp_server.py
```

## Pilares Demonstrados na Prática

| Pilar | Implementação em `langgraph-lab/` |
| :--- | :--- |
| **Orquestração** | `StateGraph` tipado (`AgentState` + `add_messages`) no case **Agente Financeiro Doméstico** com 3 especialistas (`finance_rag`, `bills`, `bill_payment`) e `recursion_limit` |
| **Memória Segura** | Checkpointer isolado por `thread_id` composto (`TENANT#family#USER#id#SESSION#id`) + `trim_messages_safely()` (nunca quebra par `tool_calls`/`ToolMessage`) |
| **Segurança & OPA** | Input Guardrail (PII redaction + prompt injection) + Policy Gate ABAC *fail-closed* (`dependent` / `partner` / `owner_admin`) |
| **RAG Multi-Tenant** | `search_kb_with_prefilter()` aplicando `tenant_id`, `allowed_domains` e `owner_id` **antes** do Top-K (`household_rules`, `bills_cashflow`, `investments_docs`, `personal_notes`) |
| **Ações Críticas (HITL)** | `approve_bill_payment` exige role `owner_admin` + `interrupt()` pausando no Checkpointer + retomada via `Command(resume=...)` com `idempotency_key` |
| **MCP (Hexagonal)** | `MCPServer` (SDK v2) expondo `search_home_finance_kb`, `get_bill_status`, `@mcp.resource()` e `@mcp.prompt()` sobre a mesma lógica de domínio |

## Evolução v1 (AWS Serverless)

A implementação original (API Gateway HTTP v2 + Cognito JWT + Lambda Python + Bedrock + DynamoDB + S3 + Langfuse) está preservada na raiz e documentada em:
- [docs/arquitetura-e-fluxo.md](docs/arquitetura-e-fluxo.md)
- [docs/passo-a-passo.md](docs/passo-a-passo.md)
