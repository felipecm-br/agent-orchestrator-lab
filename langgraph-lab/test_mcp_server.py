import asyncio
import json

from mcp_server import mcp


def test_mcp_lists_tools_and_enforces_prefilter_and_tenant():
    tools = asyncio.run(mcp.list_tools())
    tool_names = [t.name for t in tools]
    assert "search_workspace_kb" in tool_names
    assert "get_ticket_status" in tool_names

    kb_tool = next(t for t in tools if t.name == "search_workspace_kb")
    assert "query" in kb_tool.input_schema["properties"]
    assert "tenant_id" in kb_tool.input_schema["properties"]
    assert "user_id" in kb_tool.input_schema["properties"]
    assert "allowed_domains" in kb_tool.input_schema["properties"]

    # Member não vê billing_contracts nem anotação privada de outro usuário
    res_member = asyncio.run(
        mcp.call_tool(
            "search_workspace_kb",
            {
                "query": "contrato CONT-2026-88 reembolso",
                "tenant_id": "org-alpha",
                "user_id": "user-bob",
                "allowed_domains": ["public_docs", "user_notes"],
            },
        )
    )
    payload_member = json.loads(res_member.content[0].text)
    assert all(d["domain"] != "billing_contracts" for d in payload_member["results"])

    # Admin vê billing_contracts da própria org-alpha
    res_admin = asyncio.run(
        mcp.call_tool(
            "search_workspace_kb",
            {
                "query": "contrato CONT-2026-88 reembolso",
                "tenant_id": "org-alpha",
                "user_id": "user-carol",
                "allowed_domains": ["public_docs", "ops_playbooks", "billing_contracts", "user_notes"],
            },
        )
    )
    payload_admin = json.loads(res_admin.content[0].text)
    assert any(d["id"] == "doc-bill-01" for d in payload_admin["results"])

    # Ticket isolado por tenant_id
    res_tkt_ok = asyncio.run(
        mcp.call_tool("get_ticket_status", {"ticket_id": "TKT-402", "tenant_id": "org-alpha"})
    )
    assert json.loads(res_tkt_ok.content[0].text)["found"] is True

    res_tkt_cross = asyncio.run(
        mcp.call_tool("get_ticket_status", {"ticket_id": "TKT-999", "tenant_id": "org-alpha"})
    )
    assert json.loads(res_tkt_cross.content[0].text)["found"] is False


def test_mcp_exposes_resource_and_prompt():
    resources = asyncio.run(mcp.list_resources())
    assert any(str(r.uri) == "policy://acme-hub/guardrails" for r in resources)

    prompts = asyncio.run(mcp.list_prompts())
    assert any(p.name == "safe_rag_answer_prompt" for p in prompts)
