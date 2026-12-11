"""Golden-set evaluation for the managed extraction prompts.

Cases (tests/prompt_eval/cases/*.json) are synthetic US/Canada documents with
hand-checked expected values. Rendering goes through the real PromptService
(shipped defaults, sandboxed Jinja), so an eval run measures exactly what
production sends. Scoring is per field; list fields (transactions, line items,
holdings) are matched on key fields and extra rows are penalised.

Run against a model with scripts/run_prompt_eval.py. The offline tests in
tests/test_prompt_eval.py check the cases, rendering and scorer without one.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

CASES_DIR = Path(__file__).parent / "cases"
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_NUMBER_TOLERANCE = 0.011

# Prompts whose output is a JSON array rather than an object.
_ARRAY_PROMPTS = {"bank_transaction_extraction"}
# How each array prompt's output is wrapped for scoring.
_ARRAY_WRAP_KEY = {"bank_transaction_extraction": "transactions"}


@dataclass
class CaseResult:
    case_id: str
    prompt: str
    passed: int = 0
    total: int = 0
    failures: List[str] = field(default_factory=list)
    error: Optional[str] = None

    @property
    def score(self) -> float:
        return self.passed / self.total if self.total else 0.0


def load_cases(only: Optional[Iterable[str]] = None) -> List[Dict[str, Any]]:
    wanted = set(only or [])
    cases: List[Dict[str, Any]] = []
    for path in sorted(CASES_DIR.glob("*.json")):
        for case in json.loads(path.read_text(encoding="utf-8")):
            if not wanted or case["id"] in wanted or case["prompt"] in wanted:
                cases.append(case)
    return cases


# --- rendering ----------------------------------------------------------------------


def case_variables(case: Dict[str, Any]) -> Dict[str, Any]:
    variables = dict(case.get("variables") or {})
    if case["prompt"] == "bank_transaction_extraction":
        from core.services.statement_service._shared import build_statement_context

        variables["statement_context"] = build_statement_context(case.get("statement_metadata") or {})
    return variables


def render_case(case: Dict[str, Any]) -> str:
    """The exact prompt text production would send for this case."""
    from commercial.prompt_management.services.prompt_service import PromptService

    return PromptService(None).get_prompt(case["prompt"], case_variables(case))


# --- parsing ------------------------------------------------------------------------


def parse_output(prompt: str, raw: Optional[str]) -> Optional[Dict[str, Any]]:
    from core.utils.llm_structured import parse_json_object

    if not raw:
        return None
    if prompt in _ARRAY_PROMPTS:
        start = raw.find("[")
        while start != -1:  # prose may contain a "[" before the JSON array
            try:
                value, _ = json.JSONDecoder().raw_decode(raw, start)
                if isinstance(value, list):
                    return {_ARRAY_WRAP_KEY[prompt]: value}
            except ValueError:
                pass
            start = raw.find("[", start + 1)
        obj = parse_json_object(raw)
        if obj and isinstance(obj.get("transactions"), list):
            return obj
        return None
    return parse_json_object(raw)


# --- scoring ------------------------------------------------------------------------


def _to_number(value: Any) -> Optional[float]:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        text = value.strip()
        negative = text.endswith("-") or (text.startswith("(") and text.endswith(")"))
        cleaned = re.sub(r"[^\d.\-]", "", text.replace(",", "").rstrip("-"))
        if negative and not cleaned.startswith("-"):
            cleaned = "-" + cleaned
        try:
            return float(cleaned) if cleaned not in ("", "-", ".") else None
        except ValueError:
            return None
    return None


def _norm_text(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value)).strip().strip(".").casefold()


def _is_blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and value.strip().lower() in ("", "null", "none", "n/a"))


def value_matches(spec: Any, actual: Any) -> bool:
    if isinstance(spec, dict):
        if "any_of" in spec:
            return any(value_matches(option, actual) for option in spec["any_of"])
        if "contains" in spec:
            return not _is_blank(actual) and spec["contains"].casefold() in str(actual).casefold()
        if "any_of_contains" in spec:
            return not _is_blank(actual) and any(s.casefold() in str(actual).casefold() for s in spec["any_of_contains"])
        if "abs" in spec:
            number = _to_number(actual)
            return number is not None and abs(abs(number) - spec["abs"]) <= _NUMBER_TOLERANCE
        raise ValueError(f"Unknown spec {spec!r}")
    if spec is None:
        return _is_blank(actual)
    if isinstance(spec, bool):
        from core.utils.llm_structured import coerce_bool

        return coerce_bool(actual) is spec
    if isinstance(spec, (int, float)):
        number = _to_number(actual)
        return number is not None and abs(number - spec) <= _NUMBER_TOLERANCE
    if isinstance(spec, str) and _DATE_RE.match(spec):
        return isinstance(actual, str) and actual.strip()[:10] == spec
    return not _is_blank(actual) and _norm_text(actual) == _norm_text(spec)


def _score_list(name: str, spec: Dict[str, Any], actual: Any, result: CaseResult) -> None:
    items: List[Dict[str, Any]] = spec["items"]
    keys: List[str] = spec["key"]
    rows = [row for row in actual if isinstance(row, dict)] if isinstance(actual, list) else []
    unused = list(range(len(rows)))
    for index, expected in enumerate(items):
        match = next(
            (i for i in unused if all(value_matches(expected[k], rows[i].get(k)) for k in keys)),
            None,
        )
        label = f"{name}[{index}]"
        if match is None:
            result.total += len(expected)
            result.failures.append(f"{label}: no row matching {{{', '.join(f'{k}={expected[k]!r}' for k in keys)}}}")
            continue
        unused.remove(match)
        for field_name, field_spec in expected.items():
            result.total += 1
            if value_matches(field_spec, rows[match].get(field_name)):
                result.passed += 1
            else:
                result.failures.append(
                    f"{label}.{field_name}: expected {field_spec!r}, got {rows[match].get(field_name)!r}"
                )
    if unused and not spec.get("allow_extra"):
        result.total += len(unused)
        result.failures.append(f"{name}: {len(unused)} unexpected extra row(s)")


def score_output(case: Dict[str, Any], output: Optional[Dict[str, Any]]) -> CaseResult:
    result = CaseResult(case_id=case["id"], prompt=case["prompt"])
    if not isinstance(output, dict):
        result.error = "no parseable JSON in the reply"
        result.total = sum(
            sum(len(item) for item in spec["list"]["items"]) if isinstance(spec, dict) and "list" in spec else 1
            for spec in case["expected"].values()
        )
        return result
    for name, spec in case["expected"].items():
        if isinstance(spec, dict) and "list" in spec:
            _score_list(name, spec["list"], output.get(name), result)
            continue
        result.total += 1
        if value_matches(spec, output.get(name)):
            result.passed += 1
        else:
            result.failures.append(f"{name}: expected {spec!r}, got {output.get(name)!r}")
    return result


def ideal_output(case: Dict[str, Any]) -> Dict[str, Any]:
    """An output that satisfies every expectation (used to test the scorer)."""

    def ideal(spec: Any) -> Any:
        if isinstance(spec, dict):
            if "any_of" in spec:
                return ideal(spec["any_of"][0])
            if "contains" in spec:
                return spec["contains"]
            if "any_of_contains" in spec:
                return spec["any_of_contains"][0]
            if "abs" in spec:
                return spec["abs"]
            if "list" in spec:
                return [{k: ideal(v) for k, v in item.items()} for item in spec["list"]["items"]]
        return spec

    return {name: ideal(spec) for name, spec in case["expected"].items()}


# --- running ------------------------------------------------------------------------


async def run_case(case: Dict[str, Any], completion_options: Dict[str, Any]) -> Tuple[CaseResult, str]:
    from core.utils.llm_structured import text_completion

    prompt_text = render_case(case)
    json_mode = case.get("json_mode", case["prompt"] not in _ARRAY_PROMPTS)
    try:
        raw = await text_completion(
            messages=[{"role": "user", "content": prompt_text}],
            json_mode=json_mode,
            **completion_options,
        )
    except Exception as exc:  # report, don't abort the run
        result = score_output(case, None)
        result.error = f"model call failed: {exc}"
        return result, ""
    return score_output(case, parse_output(case["prompt"], raw)), raw or ""
