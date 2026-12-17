# LangGraph & MCP Lab (`langgraph-lab/`)

Laboratório local (100% gratuito, sem chamadas pagas de AWS/LLM) que evolui o loop ReAct manual de `../lambda_function.py` para padrões de produção com **LangGraph** e **MCP (Model Context Protocol — SDK Python v2)**.

## Arquivos

- `orchestrator.py` — `StateGraph` tipado (`AgentState` + `add_messages`), Checkpointer isolado por `thread_id` multi-tenant, Input Guardrail (PII + prompt injection), Policy Gate OPA fail-closed, `trim_messages_safely()`, `search_kb_with_prefilter()` e HITL (`interrupt()` + `Command(resume=...)`).
- `mcp_server.py` — `MCPServer` (SDK v2) como *Inbound Adapter* hexagonal reutilizando `search_kb_with_prefilter()`, expondo `@mcp.tool()`, `@mcp.resource()` e `@mcp.prompt()` (suporta `stdio` local e `streamable-http` na AWS).
- `test_orchestrator.py` — 5 testes cobrindo PII redaction, checkpointer multi-turno, isolamento OPA/Pre-Filter, prompt injection, HITL `interrupt`/`Command(resume)` e trimming seguro.
- `test_mcp_server.py` — 2 testes validando `list_tools()`, `input_schema`, `call_tool()` com Pre-Filter, `list_resources()` e `list_prompts()`.

## Como rodar

```bash
cd langgraph-lab
uv run pytest -v
```

Para subir o servidor MCP em modo `stdio`:

```bash
uv run python mcp_server.py
```
