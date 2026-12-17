# Agente Financeiro Doméstico — LangGraph & MCP Lab (`langgraph-lab/`)

Laboratório enxuto e 100% local (sem chamadas pagas de AWS/LLM) modelando um **Agente Financeiro Doméstico Multi-Tenant** com **LangGraph**, **MCP SDK Python v2**, **OPA/ABAC**, **Pre-Filtering** e **HITL**.

## Domínio & Matriz de Acesso

- **Isolamento Multi-Tenant:** `family-silva` × `family-souza`.
- **Papéis (`roles` no JWT):**
  - `dependent` → `household_rules`, `personal_notes` (somente `owner_id == user_id`)
  - `partner` → `household_rules`, `bills_cashflow`, `personal_notes` + consulta de contas (`bills`)
  - `owner_admin` → tudo (`investments_docs` incluso) + aprovação de pagamento (`approve_bill_payment` com HITL)
- **3 Especialistas no Grafo:** `finance_rag` (`read`), `bills` (`read` isolado por família e papel), `bill_payment` (`write` crítico com `owner_admin` + `interrupt()` + `idempotency_key`).

## Como rodar

```bash
cd langgraph-lab
uv run pytest -v
```

Para subir o servidor MCP em modo `stdio`:

```bash
uv run python mcp_server.py
```
