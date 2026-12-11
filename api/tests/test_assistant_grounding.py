"""Assistant grounding and routing determinism (no app startup, no DB).

python -m pytest tests/test_assistant_grounding.py --noconftest
"""
import importlib.util
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load(name: str, relpath: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / relpath)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def routing():
    return _load("tested_intent_routing", "commercial/ai/routers/intent_routing.py")


@pytest.fixture(scope="module")
def grounding():
    return _load("tested_grounding", "commercial/ai/routers/grounding.py")


@pytest.fixture(scope="module")
def context():
    return _load("tested_conversation_context", "commercial/ai/routers/conversation_context.py")


# --- intent normalisation -------------------------------------------------------


def test_tool_intents_has_stable_order(routing):
    # A set's iteration order varies between processes (hash randomisation),
    # which made substring routing differ between API workers.
    assert isinstance(routing.TOOL_INTENTS, tuple)


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("invoices", "invoices"),
        ("Invoices.", "invoices"),
        ('"overdue"', "overdue"),
        ("Category: payments", "payments"),
        ("overdue invoices", "overdue"),          # earliest mention, not set order
        ("invoices that are overdue", "invoices"),
        ("overdue_invoices", "overdue"),
        ("general", None),
        ("none", None),
        ("", None),
        ("something unrelated", None),
    ],
)
def test_normalize_tool_intent(routing, raw, expected):
    assert routing.normalize_tool_intent(raw) == expected


def test_normalize_is_whole_word(routing):
    # "statements" must not match inside an unrelated longer word.
    assert routing.normalize_tool_intent("misstatementsx") is None


# --- tool plan parsing ------------------------------------------------------------


def test_plan_json(routing):
    plan = routing.parse_agent_tool_plan('{"tools":[{"intent":"payments"},{"intent":"expenses","limit":4}]}')
    assert plan == [{"intent": "payments", "options": {}}, {"intent": "expenses", "options": {"limit": 4}}]


def test_plan_fenced_json_with_preamble(routing):
    plan = routing.parse_agent_tool_plan('Here is the plan:\n```json\n{"tools":[{"intent":"overdue"}]}\n```')
    assert plan == [{"intent": "overdue", "options": {}}]


def test_plan_bare_json_list(routing):
    plan = routing.parse_agent_tool_plan('```json\n[{"intent":"payments"},{"intent":"expenses"}]\n```')
    assert [tool["intent"] for tool in plan] == ["payments", "expenses"]


def test_plan_bare_intent_word(routing):
    assert routing.parse_agent_tool_plan("invoices") == [{"intent": "invoices", "options": {}}]


def test_plan_prose_is_not_substring_matched(routing):
    # When the planner ignores the JSON format (e.g. its instructions were
    # truncated), guessing an intent from prose routes to the wrong tool.
    assert routing.parse_agent_tool_plan("I think the user wants to discuss invoices and payments.") == []


def test_plan_empty_tools(routing):
    assert routing.parse_agent_tool_plan('{"tools":[],"reason":"no business data needed"}') == []


# --- history handling -------------------------------------------------------------


def test_routing_history_block_caps_turns_and_chars(grounding):
    history = [{"role": "user" if i % 2 == 0 else "assistant", "content": f"turn {i} " + "x" * 900} for i in range(10)]
    block = grounding.routing_history_block(history)
    assert "turn 9" in block and "turn 5" not in block
    assert len(block) < grounding.ROUTING_HISTORY_CHARS + 400


def test_routing_history_block_empty(grounding):
    assert grounding.routing_history_block([]) == ""
    assert grounding.routing_history_block(None) == ""


def test_normalize_history_roles(context):
    history = [
        {"role": "assistant", "content": "orphan reply"},
        {"role": "user", "content": "a"},
        {"role": "user", "content": "b"},
        {"role": "assistant", "content": "c"},
    ]
    assert context.normalize_history_roles(history) == [
        {"role": "assistant", "content": "orphan reply"},
        {"role": "user", "content": "a\n\nb"},
        {"role": "assistant", "content": "c"},
    ]


# --- grounding text ---------------------------------------------------------------


def test_assistant_date_line_uses_tenant_timezone(grounding, monkeypatch):
    import core.utils.timezone as tz

    monkeypatch.setattr(tz, "get_tenant_timezone", lambda db: "America/Toronto")
    line = grounding.assistant_date_line(None, now=datetime(2026, 12, 11, 2, 0, tzinfo=timezone.utc))
    # 02:00 UTC on the 11th is still the 10th in Toronto.
    assert line == "Today is Thursday, 2026-12-10 (timezone: America/Toronto)."


def test_assistant_date_line_invalid_timezone_falls_back(grounding, monkeypatch):
    import core.utils.timezone as tz

    monkeypatch.setattr(tz, "get_tenant_timezone", lambda db: "Not/AZone")
    line = grounding.assistant_date_line(None, now=datetime(2026, 12, 10, 12, tzinfo=timezone.utc))
    assert line.endswith("(timezone: UTC).")


def test_general_system_prompt_forbids_invented_data_and_fake_actions(grounding):
    prompt = grounding.general_system_prompt("Today is X.")
    assert "Today is X." in prompt
    assert "NOT retrieved" in prompt
    assert "Never say you created" in prompt
    assert "currencies" in prompt
