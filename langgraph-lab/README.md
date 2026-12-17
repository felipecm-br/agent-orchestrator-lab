# LangGraph Mini-Lab — Orquestração, Memória Segura, OPA & HITL

Laboratório local (100% gratuito, sem chamadas pagas de AWS/LLM) que evolui o loop ReAct manual de `../lambda_function.py` para os padrões de produção em **LangGraph**:

- **`StateGraph` + `AgentState` tipado (`add_messages`)**
- **Checkpointer isolado por `thread_id`** (`TENANT#<cnpj>#USER#<id>#SESSION#<id>`)
- **Input Guardrail determinístico** (PII redaction + detecção de prompt injection)
- **Policy Gate estilo OPA (ABAC fail-closed)** gerando `allowed_domains` para **Pre-Filtering antes do Top-K**
- **Trimming seguro de memória** (`trim_messages_safely` — nunca quebra par `tool_calls` → `ToolMessage`)
- **Human-in-the-Loop (`interrupt()` + `Command(resume=...)`)** para tools `write` com `idempotency_key`

## Como rodar

```bash
cd langgraph-lab
uv run pytest -v
```
