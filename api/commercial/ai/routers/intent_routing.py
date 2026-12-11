# Copyright (c) 2026 YourFinanceWORKS
# This file is part of the Commercial module of YourFinanceWORKS.
# This code is NOT licensed under AGPLv3.
# Usage requires a valid YourFinanceWORKS Commercial License.
# See LICENSE-COMMERCIAL.txt for details.

import json
import re

from core.utils.llm_structured import parse_json_object

# Ordered (a tuple, not a set): set iteration order varies between processes,
# which made substring routing pick different intents on different workers.
TOOL_INTENTS = (
    "analyze_patterns",
    "suggest_actions",
    "payments",
    "clients",
    "invoices",
    "expenses",
    "statements",
    "currencies",
    "outstanding",
    "overdue",
    "statistics",
    "investments",
    "cashflow",
)

_NO_TOOL_ANSWERS = {"none", "general", "no_tool", "no tools", "no-tool", "no_tools"}
# Letters-only boundaries, so "overdue_invoices" still finds "overdue" while
# "misstatementsx" doesn't match "statements".
_INTENT_PATTERNS = {intent: re.compile(rf"(?<![a-z]){re.escape(intent)}(?![a-z])") for intent in TOOL_INTENTS}


def _clean_answer(raw: str) -> str:
    text = raw.strip().lower()
    text = re.sub(r"^(category|intent)\s*:\s*", "", text)
    return text.strip(" \t\n\"'`.,;:!")


def parse_agent_tool_plan(raw_plan: str | None, *, max_tools: int = 3) -> list[dict]:
    """Parse the model's JSON tool plan into known MCP intents and args.

    Only a JSON plan or a bare intent word is accepted. Prose is not
    substring-matched: when the planner ignores the format (e.g. its
    instructions were truncated) a guessed intent routes to the wrong tool, and
    an empty plan safely falls through to the single-intent classifier.
    """
    if not raw_plan:
        return []

    payload = _leading_json_array(raw_plan)
    if payload is None:
        payload = parse_json_object(raw_plan)
    raw_tools: list = []
    if isinstance(payload, list):
        raw_tools = payload
    elif isinstance(payload, dict):
        tools_value = payload.get("tools") or payload.get("tool") or payload.get("intents") or payload.get("intent")
        if isinstance(tools_value, list):
            raw_tools = tools_value
        elif isinstance(tools_value, str):
            raw_tools = [tools_value]
    elif _clean_answer(raw_plan) in TOOL_INTENTS:
        raw_tools = [_clean_answer(raw_plan)]

    tools = []
    for raw_tool in raw_tools:
        options = {}
        if isinstance(raw_tool, dict):
            intent = _exact_intent(
                str(raw_tool.get("intent") or raw_tool.get("name") or raw_tool.get("tool") or "")
            )
            raw_limit = raw_tool.get("limit")
            if raw_limit is not None:
                try:
                    options["limit"] = max(1, min(100, int(raw_limit)))
                except (TypeError, ValueError):
                    pass
        else:
            intent = _exact_intent(str(raw_tool))

        if intent and not any(tool["intent"] == intent for tool in tools):
            tools.append({"intent": intent, "options": options})
        if len(tools) >= max_tools:
            break
    return tools


def _leading_json_array(text: str) -> list | None:
    """A plan given as a bare list, e.g. [{"intent":"a"},{"intent":"b"}]."""
    bracket, brace = text.find("["), text.find("{")
    if bracket == -1 or (brace != -1 and brace < bracket):
        return None
    try:
        value, _ = json.JSONDecoder().raw_decode(text, bracket)
    except ValueError:
        return None
    return value if isinstance(value, list) else None


def _exact_intent(raw: str) -> str | None:
    cleaned = _clean_answer(raw)
    return cleaned if cleaned in TOOL_INTENTS else None


def normalize_tool_intent(raw_intent: str | None) -> str | None:
    """Normalize a one-word routing answer (e.g. "Invoices.") to a known intent.

    Exact match first; otherwise the intent mentioned EARLIEST as a whole word,
    so "overdue invoices" is overdue regardless of iteration order.
    """
    if not raw_intent:
        return None

    normalized = _clean_answer(raw_intent)
    if normalized in _NO_TOOL_ANSWERS:
        return None
    if normalized in TOOL_INTENTS:
        return normalized

    best: tuple[int, str] | None = None
    for intent, pattern in _INTENT_PATTERNS.items():
        match = pattern.search(normalized)
        if match and (best is None or match.start() < best[0]):
            best = (match.start(), intent)
    return best[1] if best else None
