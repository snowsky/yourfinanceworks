"""Static wiring checks for the MCP server (no fastmcp import needed).

The MCP server has three layers: server/*.py registers tools, tools/*.py holds the
logic mixins, api_client.py makes the HTTP calls. Mismatches between the layers
only show up when a model calls the tool, so they are checked here from source.
"""
import ast
import collections
import os
from pathlib import Path

ROOT = Path(os.environ.get("MCP_ROOT") or Path(__file__).resolve().parents[1] / "MCP")


def _parse(path):
    return ast.parse(path.read_text())


def _is_mcp_tool(fn):
    for d in fn.decorator_list:
        target = d.func if isinstance(d, ast.Call) else d
        if isinstance(target, ast.Attribute) and target.attr == "tool":
            return True
    return False


def _server_tools():
    tools = []
    for path in sorted((ROOT / "server").glob("*.py")):
        for node in _parse(path).body:
            if isinstance(node, (ast.AsyncFunctionDef, ast.FunctionDef)) and _is_mcp_tool(node):
                tools.append((path.name, node))
    return tools


def _methods(path, class_suffix=None):
    out = {}
    for node in _parse(path).body:
        if isinstance(node, ast.ClassDef):
            for item in node.body:
                if isinstance(item, (ast.AsyncFunctionDef, ast.FunctionDef)):
                    out[item.name] = item
    return out


def _tools_layer_methods():
    out = {}
    for path in sorted((ROOT / "tools").glob("*.py")):
        out.update(_methods(path))
    return out


def _calls_on(node, owner_chain):
    """Yield Call nodes of the form <owner_chain>.<method>(...) inside node."""
    for sub in ast.walk(node):
        if isinstance(sub, ast.Call) and isinstance(sub.func, ast.Attribute):
            chain = []
            cur = sub.func.value
            while isinstance(cur, ast.Attribute):
                chain.append(cur.attr)
                cur = cur.value
            if isinstance(cur, ast.Name):
                chain.append(cur.id)
            if list(reversed(chain)) == owner_chain:
                yield sub


def test_no_tool_name_is_registered_twice():
    seen = collections.defaultdict(list)
    for fname, fn in _server_tools():
        seen[fn.name].append(fname)
    dupes = {k: v for k, v in seen.items() if len(v) > 1}
    assert not dupes, f"registered more than once (the later one silently wins): {dupes}"


def test_every_server_tool_calls_a_tools_method_with_matching_arguments():
    methods = _tools_layer_methods()
    problems = []
    for fname, fn in _server_tools():
        for call in _calls_on(fn, ["server_context", "tools"]):
            name = call.func.attr
            target = methods.get(name)
            if target is None:
                problems.append(f"{fname}:{fn.name} calls tools.{name}, which does not exist")
                continue
            args = target.args
            params = [a.arg for a in args.args if a.arg != "self"] + [a.arg for a in args.kwonlyargs]
            required = [a.arg for a in args.args[1:][: len(args.args) - 1 - len(args.defaults)]]
            required += [a.arg for a, d in zip(args.kwonlyargs, args.kw_defaults) if d is None]
            given = [k.arg for k in call.keywords if k.arg]
            if any(k.arg is None for k in call.keywords):
                continue  # **kwargs passthrough
            if args.kwarg is None:
                bad = [k for k in given if k not in params]
                if bad:
                    problems.append(f"{fname}:{fn.name} passes {bad} to tools.{name}({params})")
            missing = [r for r in required if r not in given and len(call.args) == 0]
            if missing:
                problems.append(f"{fname}:{fn.name} does not pass required {missing} to tools.{name}")
    assert not problems, "\n".join(problems)


def test_every_tools_method_calls_an_existing_api_client_method():
    client_methods = set(_methods(ROOT / "api_client.py"))
    problems = []
    for path in sorted((ROOT / "tools").glob("*.py")):
        for node in _parse(path).body:
            if isinstance(node, ast.ClassDef):
                for item in node.body:
                    if isinstance(item, (ast.AsyncFunctionDef, ast.FunctionDef)):
                        for call in _calls_on(item, ["self", "api_client"]):
                            if call.func.attr.startswith("_"):
                                continue
                            if call.func.attr not in client_methods:
                                problems.append(
                                    f"{path.name}:{item.name} calls api_client.{call.func.attr}, which does not exist"
                                )
    assert not problems, "\n".join(problems)


def test_removed_broken_tools_stay_removed():
    names = {fn.name for _, fn in _server_tools()}
    gone = {
        "create_inventory_purchase_expense",  # route removed from the API
        "list_tenant_users", "create_tenant_user", "update_tenant_user",
        "delete_tenant_user", "get_system_stats", "export_tenant_data", "import_tenant_data",
    }  # these called routes that do not exist
    assert not (names & gone), names & gone


def test_approval_decision_tool_routes_to_approve_or_reject():
    src = (ROOT / "server" / "statements.py").read_text()
    assert "tools.reject_expense(" in src and "tools.approve_expense(approval_id=approval_id, notes=notes)" in src
    assert "decision=decision" not in src


def test_pdf_upload_uses_the_real_route_and_field():
    src = (ROOT / "api_client.py").read_text()
    assert "/invoices/process-pdf" in src and "/invoices/upload-pdf" not in src
    assert '"pdf_file"' in src


def test_invoice_email_sends_the_apis_custom_message_field():
    src = (ROOT / "tools" / "invoices.py").read_text()
    assert 'email_data["custom_message"]' in src and 'email_data["message"]' not in src


# --- behaviour: the list endpoints answer {"items": [...], "total": n} -----------------

import asyncio
from datetime import datetime, timedelta, timezone

from MCP.api_client import InvoiceAPIClient, _page_items
from MCP.tools import InvoiceTools


def _client(pages):
    """An API client whose list endpoints answer with the paginated shape."""
    client = InvoiceAPIClient(base_url="http://api.test", email="a@example.test", password="x")

    async def fake_request(method, path, **kwargs):
        key = {"/clients/": "clients", "/invoices/": "invoices"}.get(path)
        if key is None:
            raise AssertionError(f"unexpected call {method} {path}")
        params = kwargs.get("params") or {}
        skip, limit = params.get("skip", 0), params.get("limit", 100)
        rows = pages[key]["items"]
        return {"items": rows[skip:skip + limit], "total": len(rows)}  # a real page, empty past the end

    client._make_request = fake_request
    return client


def _paged(items):
    return {"items": items, "total": len(items)}


def test_page_items_unwraps_the_paginated_shape():
    assert _page_items({"items": [{"id": 1}], "total": 1}) == [{"id": 1}]
    assert _page_items([{"id": 2}]) == [{"id": 2}]
    assert _page_items({"total": 0}) == []
    assert _page_items(None) == []


def test_list_clients_and_invoices_return_plain_lists():
    pages = {"clients": _paged([{"id": 1, "name": "Acme"}]), "invoices": _paged([{"id": 9}])}
    client = _client(pages)
    assert asyncio.run(client.list_clients()) == [{"id": 1, "name": "Acme"}]
    assert asyncio.run(client.list_invoices()) == [{"id": 9}]


def test_search_and_overdue_tools_work_on_paginated_responses():
    yesterday = (datetime.now(timezone.utc) - timedelta(days=3)).date().isoformat()
    pages = {
        "clients": _paged([
            {"id": 1, "name": "Acme Corp", "email": "a@example.test", "balance": 50},
            {"id": 2, "name": "Zed", "email": "z@example.test", "balance": 0},
        ]),
        "invoices": _paged([
            {"id": 7, "number": "INV-7", "status": "sent", "due_date": yesterday, "amount": 10, "client_id": 1, "client_name": "Acme Corp"},
            {"id": 8, "number": "INV-8", "status": "paid", "due_date": yesterday, "amount": 20, "client_id": 2, "client_name": "Zed"},
        ]),
    }
    client = _client(pages)

    found = asyncio.run(client.search_clients("acme"))
    assert [c["id"] for c in found] == [1]
    found = asyncio.run(client.search_invoices("INV-7"))
    assert [i["id"] for i in found] == [7]
    owing = asyncio.run(client.get_clients_with_outstanding_balance())
    assert [c["id"] for c in owing] == [1]
    overdue = asyncio.run(client.get_overdue_invoices())
    assert [i["id"] for i in overdue] == [7]


def test_analyze_invoice_patterns_runs_on_paginated_responses():
    pages = {
        "clients": _paged([{"id": 1, "name": "Acme Corp"}]),
        "invoices": _paged([
            {"id": 7, "status": "sent", "due_date": "2020-01-01T00:00:00", "amount": 10, "client_id": 1, "created_at": "2019-12-01T00:00:00"},
            {"id": 8, "status": "paid", "due_date": "2020-01-01T00:00:00", "amount": 20, "client_id": 1,
             "created_at": "2019-12-01T00:00:00", "paid_date": "2019-12-20T00:00:00"},
        ]),
    }
    tools = InvoiceTools(_client(pages))
    result = asyncio.run(tools.analyze_invoice_patterns())
    assert result["success"], result
