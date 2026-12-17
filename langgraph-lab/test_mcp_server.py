import asyncio
import json

from mcp_server import mcp


def test_mcp_lists_tools_and_executes_with_prefilter():
    tools = asyncio.run(mcp.list_tools())
    tool_names = [t.name for t in tools]
    assert "search_company_kb" in tool_names

    # Verifica que o JSON Schema (input_schema) foi gerado automaticamente
    kb_tool = next(t for t in tools if t.name == "search_company_kb")
    assert "query" in kb_tool.input_schema["properties"]
    assert "tenant_id" in kb_tool.input_schema["properties"]
    assert "allowed_domains" in kb_tool.input_schema["properties"]

    # Executa tools/call respeitando Pre-Filter (ap_operator não vê doc de câmbio fx)
    result_ap = asyncio.run(
        mcp.call_tool(
            "search_company_kb",
            {
                "query": "contrato de câmbio ACC-2026-0491",
                "tenant_id": "cnpj-111",
                "allowed_domains": ["accounts_payable"],
            },
        )
    )
    payload_ap = json.loads(result_ap.content[0].text)
    assert all(d["domain"] == "accounts_payable" for d in payload_ap["results"])
    assert all(d["id"] != "doc-fx-01" for d in payload_ap["results"])

    # Com domínio fx autorizado, retorna apenas o doc do mesmo tenant
    result_fx = asyncio.run(
        mcp.call_tool(
            "search_company_kb",
            {
                "query": "contrato de câmbio ACC-2026-0491",
                "tenant_id": "cnpj-111",
                "allowed_domains": ["fx"],
            },
        )
    )
    payload_fx = json.loads(result_fx.content[0].text)
    assert payload_fx["count"] == 1
    assert payload_fx["results"][0]["id"] == "doc-fx-01"


def test_mcp_exposes_resource_and_prompt():
    resources = asyncio.run(mcp.list_resources())
    assert any(str(r.uri) == "policy://guardrails/summary" for r in resources)

    prompts = asyncio.run(mcp.list_prompts())
    assert any(p.name == "safe_rag_answer_prompt" for p in prompts)
