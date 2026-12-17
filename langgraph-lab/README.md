# Acme Hub — LangGraph & MCP Lab (`langgraph-lab/`)

Case genérico de **Multi-Tenant SaaS Workspace (Helpdesk & Operações)** 100% executável localmente (sem chamadas pagas de AWS/LLM) demonstrando **LangGraph** + **MCP SDK Python v2** + **OPA/ABAC** + **HITL**.

## Domínio & Matriz de Acesso (Acme Hub)

- **Isolamento Multi-Tenant:** `org-alpha` × `org-beta`.
- **Papéis (`roles` no JWT):**
  - `member` → `public_docs`, `user_notes` (somente `owner_id == user_id`)
  - `operator` → `public_docs`, `ops_playbooks`, `user_notes`
  - `admin` → `public_docs`, `ops_playbooks`, `billing_contracts`, `user_notes` + aprovação de `approve_refund` (HITL)
- **3 Especialistas no Grafo:** `docs_rag` (`read`), `tickets` (`read` isolado por tenant), `billing_refund` (`write` crítico com `admin` + `interrupt()` + `idempotency_key`).

## Arquivos

- `orchestrator.py` — `StateGraph` tipado (`AgentState` + `add_messages`), Checkpointer isolado por `thread_id`, Input Guardrail (PII + prompt injection), Policy Gate OPA fail-closed, `trim_messages_safely()`, `search_kb_with_prefilter()` e HITL (`interrupt()` + `Command(resume=...)`).
- `mcp_server.py` — `MCPServer` (SDK v2) como *Inbound Adapter* hexagonal expondo `search_workspace_kb`, `get_ticket_status`, `policy://acme-hub/guardrails` e `safe_rag_answer_prompt`.
- `test_orchestrator.py` & `test_mcp_server.py` — 8 testes automatizados validando isolamento por tenant, papel, `owner_id`, PII, HITL, trimming seguro e protocolo MCP.

## Como rodar

```bash
cd langgraph-lab
uv run pytest -v
```

Para subir o servidor MCP em modo `stdio`:

```bash
uv run python mcp_server.py
```
