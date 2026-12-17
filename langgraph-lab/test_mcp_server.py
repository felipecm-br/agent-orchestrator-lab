import asyncio
import json

from mcp_server import mcp


def test_mcp_lists_tools_and_enforces_prefilter_and_family_scope():
    tools = asyncio.run(mcp.list_tools())
    tool_names = [t.name for t in tools]
    assert "search_home_finance_kb" in tool_names
    assert "get_bill_status" in tool_names

    kb_tool = next(t for t in tools if t.name == "search_home_finance_kb")
    assert "query" in kb_tool.input_schema["properties"]
    assert "tenant_id" in kb_tool.input_schema["properties"]
    assert "user_id" in kb_tool.input_schema["properties"]
    assert "allowed_domains" in kb_tool.input_schema["properties"]

    # Dependente não vê investments_docs nem anotações privadas de outro membro
    res_dep = asyncio.run(
        mcp.call_tool(
            "search_home_finance_kb",
            {
                "query": "reserva de emergência APOLICE-AUTO-2026",
                "tenant_id": "family-silva",
                "user_id": "user-pedro",
                "allowed_domains": ["household_rules", "personal_notes"],
            },
        )
    )
    payload_dep = json.loads(res_dep.content[0].text)
    assert all(d["domain"] != "investments_docs" for d in payload_dep["results"])

    # Responsável (owner_admin) vê investments_docs da própria família
    res_owner = asyncio.run(
        mcp.call_tool(
            "search_home_finance_kb",
            {
                "query": "reserva de emergência APOLICE-AUTO-2026",
                "tenant_id": "family-silva",
                "user_id": "user-pai",
                "allowed_domains": [
                    "household_rules",
                    "bills_cashflow",
                    "investments_docs",
                    "personal_notes",
                ],
            },
        )
    )
    payload_owner = json.loads(res_owner.content[0].text)
    assert any(d["id"] == "doc-inv-01" for d in payload_owner["results"])

    # Conta isolada por família (tenant_id)
    res_bill_ok = asyncio.run(
        mcp.call_tool("get_bill_status", {"bill_id": "CONTA-LUZ-12", "tenant_id": "family-silva"})
    )
    assert json.loads(res_bill_ok.content[0].text)["found"] is True

    res_bill_cross = asyncio.run(
        mcp.call_tool("get_bill_status", {"bill_id": "CONTA-SOUZA-99", "tenant_id": "family-silva"})
    )
    assert json.loads(res_bill_cross.content[0].text)["found"] is False


def test_mcp_exposes_resource_and_prompt():
    resources = asyncio.run(mcp.list_resources())
    assert any(str(r.uri) == "policy://home-finance/guardrails" for r in resources)

    prompts = asyncio.run(mcp.list_prompts())
    assert any(p.name == "safe_finance_answer_prompt" for p in prompts)
