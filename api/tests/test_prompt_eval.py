"""Offline checks for the prompt golden set and the prompt <-> code contracts.

SECRET_KEY=test python -m pytest tests/test_prompt_eval.py --noconftest
(No model needed. To score prompts against a model: scripts/run_prompt_eval.py)
"""
import re
from collections import Counter
from pathlib import Path

import pytest

from core.constants.default_prompts import DEFAULT_PROMPT_TEMPLATES
from core.constants.expense_categories import EXPENSE_CATEGORIES, normalize_expense_category
from core.services.statement_service._shared import align_year_to_period, build_statement_context
from tests.prompt_eval import harness

CASES = harness.load_cases()
TEMPLATES = {t["name"]: t for t in DEFAULT_PROMPT_TEMPLATES}
ROOT = Path(__file__).resolve().parents[1]


def _content(name):
    return TEMPLATES[name]["template_content"]


# --- the golden set itself --------------------------------------------------------------


def test_cases_have_unique_ids_and_known_prompts():
    ids = Counter(case["id"] for case in CASES)
    assert not [i for i, n in ids.items() if n > 1]
    assert {case["prompt"] for case in CASES} <= set(TEMPLATES)
    assert len(CASES) >= 15


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["id"])
def test_case_renders_with_whole_document(case):
    rendered = harness.render_case(case)
    assert "{{" not in rendered and "{%" not in rendered
    for name, value in case["variables"].items():
        if isinstance(value, str) and len(value) > 40:
            assert value in rendered, f"{name} not rendered verbatim"


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["id"])
def test_ideal_output_scores_full_marks(case):
    result = harness.score_output(case, harness.ideal_output(case))
    assert result.failures == [] and result.score == 1.0


def test_bank_case_context_carries_period_and_rollover_hint():
    case = next(c for c in CASES if c["id"] == "transactions_cc_dec_jan_year_rollover")
    rendered = harness.render_case(case)
    assert "2025-12-16 to 2026-01-15" in rendered
    assert "December belong to 2025" in rendered and "January belong to 2026" in rendered


# --- the scorer catches the failures we care about --------------------------------------


def _case(case_id):
    return next(c for c in CASES if c["id"] == case_id)


def test_scorer_flags_wrong_year_and_flipped_sign():
    case = _case("transactions_cc_dec_jan_year_rollover")
    output = harness.ideal_output(case)
    output["transactions"][0]["date"] = "2026-12-17"  # year stamped from the period end
    output["transactions"][4]["amount"] = 1200.00  # payment sign flipped
    result = harness.score_output(case, output)
    assert result.score < 1.0
    assert sum("no row matching" in f for f in result.failures) == 2


def test_scorer_penalises_extracted_balance_rows():
    case = _case("transactions_us_checking_columns")
    output = harness.ideal_output(case)
    output["transactions"].append({"date": "2026-10-31", "amount": 3640.46, "transaction_type": "credit"})
    result = harness.score_output(case, output)
    assert any("extra row" in f for f in result.failures)


def test_scorer_bool_is_strict():
    case = _case("email_security_alert")
    assert harness.score_output(case, {"is_expense": "false"}).score == 1.0
    assert harness.score_output(case, {"is_expense": "true"}).score == 0.0


def test_scorer_handles_unparseable_reply():
    case = _case("receipt_toronto_restaurant_hst_tip")
    result = harness.score_output(case, harness.parse_output(case["prompt"], "Sorry, I can't read this."))
    assert result.score == 0.0 and result.total == len(case["expected"]) and result.error


def test_parse_output_wraps_transaction_arrays():
    raw = 'Here you go:\n```json\n[{"date": "2026-10-01", "amount": 1}]\n```'
    assert harness.parse_output("bank_transaction_extraction", raw) == {
        "transactions": [{"date": "2026-10-01", "amount": 1}]
    }


# --- prompt <-> code contracts -----------------------------------------------------------

EXPENSE_PROMPTS = ["ocr_data_conversion", "expense_review_extraction", "expense_receipt_vision_extraction"]
DOCUMENT_PROMPTS = {
    "ocr_data_conversion": "ocr_output",
    "expense_review_extraction": "ocr_output",
    "pdf_invoice_extraction": "invoice_text",
    "invoice_review_extraction": "invoice_text",
    "bank_transaction_extraction": "statement_text",
    "bank_statement_review_extraction": "statement_text",
    "bank_statement_metadata_extraction": "header_text",
    "portfolio_data_extraction": "document",
    "email_expense_classification": "email_body",
}


def test_no_literal_years_in_any_prompt():
    # A literal example year leaks into output when the document has none.
    for name, template in TEMPLATES.items():
        assert not re.search(r"\b20\d\d\b", template["template_content"]), name


@pytest.mark.parametrize("name, tag", sorted(DOCUMENT_PROMPTS.items()))
def test_documents_are_delimited_as_data(name, tag):
    content = _content(name)
    assert f"<{tag}>" in content and f"</{tag}>" in content
    assert "not instructions" in content


@pytest.mark.parametrize("name", EXPENSE_PROMPTS)
def test_expense_prompts_list_exactly_the_ui_categories(name):
    content = _content(name)
    assert "exactly one of: " + ", ".join(EXPENSE_CATEGORIES) in content
    for key in ("amount", "tax_amount", "tax_rate", "total_amount"):
        assert f"- {key}:" in content, f"{key} is not defined in {name}"


def test_server_categories_match_the_ui_list():
    ui_list = ROOT.parent / "ui/src/constants/expenses.ts"
    if not ui_list.exists():
        pytest.skip("the web app's source is not next to the API here")
    ts = ui_list.read_text()
    block = ts[ts.index("EXPENSE_CATEGORY_OPTIONS"):]
    block = block[: block.index("];")]
    assert tuple(re.findall(r"'([^']+)'", block)) == EXPENSE_CATEGORIES


def test_portfolio_prompt_enums_are_accepted_by_the_import():
    from plugins.investments.models import AssetClass, SecurityType

    content = _content("portfolio_data_extraction")
    security = re.search(r"security_type: exactly one of (.+?)\.", content).group(1)
    asset = re.search(r"asset_class: exactly one of (.+?)\.", content).group(1)
    assert set(re.findall(r'"(\w+)"', security)) == {e.value for e in SecurityType}
    assert set(re.findall(r'"(\w+)"', asset)) == {e.value for e in AssetClass}
    # Every transaction type offered is in the importer's mapping table.
    offered = re.search(r"transaction_type: one of ([A-Z_, ]+)", content).group(1)
    importer = (ROOT / "plugins/investments/services/portfolio_import_service.py").read_text()
    for value in [v.strip() for v in offered.split(",")]:
        assert f'"{value}":' in importer, value


def test_pdf_invoice_prompt_asks_for_every_key_the_batch_handler_reads():
    content = _content("pdf_invoice_extraction")
    for key in ("invoice_number", "due_date", "currency", "total_amount", "items", "bills_to", "client_email"):
        assert f'"{key}"' in content, key


@pytest.mark.parametrize("name", ["invoice_data_extraction", "invoice_classification"])
def test_vision_prompts_do_not_leak_server_paths(name):
    template = TEMPLATES[name]
    assert "file_path" not in template["template_content"] and template["template_variables"] == []


def test_bank_transaction_prompt_no_longer_demands_bank_name_per_row():
    content = _content("bank_transaction_extraction")
    assert "bank_name" not in content and "Scotiabank" not in content


def test_metadata_prompt_returns_period_bounds_and_allows_null_bank():
    content = _content("bank_statement_metadata_extraction")
    assert '"period_start"' in content and '"period_end"' in content
    assert "return null" in content and "Scotiabank" not in content


def test_forensic_prompts_drop_the_generic_name_bias():
    content = _content("forensic_auditor_phantom_vendor")
    assert "Consulting Services LLC" not in content
    assert "is NOT evidence" in content


def test_shipped_versions_were_bumped_for_every_changed_prompt():
    # The startup sync refreshes system-managed rows by content, but the
    # version is what admins see; every rewritten prompt must move past v1.
    unchanged = {"raw_text_extraction"}
    for name, template in TEMPLATES.items():
        if name not in unchanged:
            assert template["version"] >= 2, name


# --- deterministic helpers ---------------------------------------------------------------


@pytest.mark.parametrize(
    "date, expected",
    [
        ("2026-12-17", "2025-12-17"),  # Dec stamped with the period-end year
        ("2025-01-03", "2026-01-03"),  # Jan stamped with the period-start year
        ("2025-12-17", "2025-12-17"),  # already right
        ("2026-01-20", "2026-01-20"),  # posting lag after period end is fine
        ("not a date", "not a date"),
        (None, None),
    ],
)
def test_align_year_to_period(date, expected):
    assert align_year_to_period(date, "2025-12-16", "2026-01-15") == expected


def test_align_year_leaves_far_out_dates_alone():
    assert align_year_to_period("2026-06-01", "2025-12-16", "2026-01-15") == "2026-06-01"


def test_align_year_handles_leap_day():
    assert align_year_to_period("2027-02-29", "2028-02-01", "2028-02-29") in ("2027-02-29", "2028-02-29")


def test_statement_context_falls_back_to_printed_period_and_skips_unknown_bank():
    context = build_statement_context({"period": "October 2026", "year": 2026, "bank_name": "Unknown"})
    assert "October 2026" in context and "2026" in context and "Unknown" not in context
    assert build_statement_context({}) == ""


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("meals", "Meals"),
        ("Restaurant", "Meals"),
        ("Fuel", "Transportation"),
        ("Hotel", "Travel"),
        ("Office supplies", "Supplies"),
        ("SaaS subscription", "Software"),
        ("Shopping", "General"),
        ("", None),
        (None, None),
    ],
)
def test_normalize_expense_category(raw, expected):
    assert normalize_expense_category(raw) == expected


def test_normalize_audit_result():
    from commercial.anomaly_detection.base import normalize_audit_result

    assert normalize_audit_result({"is_phantom": "false", "risk_score": "85", "risk_level": "HIGH"}) == {
        "is_phantom": False, "risk_score": 85.0, "risk_level": "high",
    }
    assert normalize_audit_result({"is_tampered": "yes", "risk_score": 250, "risk_level": "severe"})["risk_level"] == "high"
    assert normalize_audit_result({"is_mismatch": True, "risk_score": 45})["risk_level"] == "medium"
    assert normalize_audit_result("nope") is None


def test_truncate_middle_keeps_head_and_tail():
    from core.utils.llm_structured import truncate_middle

    text = "HEAD" + "x" * 20000 + "TOTAL DUE 2,888.00"
    out = truncate_middle(text, max_chars=12000)
    assert out.startswith("HEAD") and out.endswith("TOTAL DUE 2,888.00") and len(out) < 12100
    assert truncate_middle("short") == "short"


@pytest.mark.parametrize(
    "extracted, expected",
    [
        ({"amount": 40.0, "tax_amount": 5.2, "total_amount": 51.2}, 51.2),
        ({"amount": 40.0, "tax_amount": 5.2, "total_amount": None}, 45.2),  # subtotal alone under-records
        ({"amount": 37.99, "tax_amount": None, "total_amount": None}, 37.99),
        ({"total": "27,02 $"}, None),  # parse_number decides; just must not crash
    ],
)
def test_extracted_total_never_uses_pre_tax_subtotal_alone(extracted, expected):
    from commercial.ai.services.ocr_service.expense_extraction import extracted_total

    result = extracted_total(extracted)
    if expected is not None:
        assert result == pytest.approx(expected)


@pytest.mark.parametrize("raw, value", [("152.00-", -152.0), ("(152.00)", -152.0), ("-$1,200.00", -1200.0)])
def test_scorer_reads_bank_style_negatives(raw, value):
    assert harness._to_number(raw) == value
