# Acme Hub — LangGraph & MCP Lab (`langgraph-lab/`)

Pacote Python modular (`acme_hub/`) e 100% local (sem chamadas pagas de AWS/LLM) modelando uma **Central SaaS Multi-Tenant de Helpdesk & Operações** com **LangGraph**, **Memória Segura**, **Guardrails**, **Policy Gate fail-closed**, **HITL** e **MCP SDK Python v2**.

## Estrutura Modular (Arquitetura Hexagonal)

```text
langgraph-lab/
├── acme_hub/
│   ├── models.py      # AuthContext (JWT), PolicyDecision, AgentState
│   ├── security.py    # PII redaction, Prompt Injection, Policy Gate (fail-closed)
│   ├── memory.py      # trim_messages_safely() (nunca quebra toolUse/toolResult)
│   ├── domain.py      # KB + search_kb_with_prefilter() + get_ticket_scoped()
│   ├── graph.py       # Inbound Adapter LangGraph (StateGraph, Checkpointer, HITL)
│   └── mcp_server.py  # Inbound Adapter MCP (SDK v2) reutilizando domain.py
├── tests/
│   ├── test_orchestrator.py
│   └── test_mcp_server.py
└── pyproject.toml     # pytest + ruff
```

## Como validar (Lint + Testes)

```bash
cd langgraph-lab
uv run ruff check .
uv run pytest -v
```

Para subir o servidor MCP em modo `stdio`:

```bash
uv run python -m acme_hub.mcp_server
```
