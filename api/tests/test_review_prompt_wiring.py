"""Unit tests for the review pipeline's prompt wiring and comparison logic.

Pure unit tests: no database or LLM. Run with
    python -m pytest tests/test_review_prompt_wiring.py --noconftest
"""
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from core.models.models_per_tenant import Expense, Invoice
from core.services.review_service import ReviewService
from core.services.statement_service._shared import normalize_card_type
from core.services.statement_service.extraction import clean_page_text


def _service() -> ReviewService:
    return ReviewService(db_session=MagicMock())


def _expense(**overrides) -> Expense:
    fields = dict(
        amount=113.0,
        total_amount=113.0,
        currency="USD",
        vendor="Acme Coffee",
        category="Meals",
        expense_date=datetime(2024, 1, 15, tzinfo=timezone.utc),
    )
    fields.update(overrides)
    return Expense(**fields)


def _invoice(**overrides) -> Invoice:
    fields = dict(
        number="INV-001",
        amount=500.0,
        currency="USD",
        due_date=datetime(2024, 2, 15),
    )
    fields.update(overrides)
    return Invoice(**fields)


# --- Expense comparison -------------------------------------------------------


EXPENSE_REVIEW_OUTPUT = {
    # Shape returned by the expense_review_extraction prompt.
    "amount": 100.0,  # subtotal-ish; total_amount is the canonical total
    "currency": "usd",
    "expense_date": "2024-01-15",
    "category": "Meals",
    "vendor": "Acme Coffee",
    "tax_rate": 13,
    "tax_amount": 13.0,
    "total_amount": 113,
    "payment_method": None,
    "reference_number": None,
    "notes": None,
}


def test_expense_matching_review_has_no_diff():
    result = _service()._compare_results(_expense(), dict(EXPENSE_REVIEW_OUTPUT))
    assert result["diffs"] == []
    assert result["has_diff"] is False


def test_expense_alias_keys_absent_from_review_are_not_diffs():
    # Regression: comparing under "vendor_name"/"date" (absent from the review
    # output) flagged every expense that had a vendor or date.
    result = _service()._compare_results(_expense(), dict(EXPENSE_REVIEW_OUTPUT))
    fields = {d["field"] for d in result["diffs"]}
    assert "vendor_name" not in fields
    assert "date" not in fields


def test_expense_date_compared_by_calendar_day():
    # Regression: tz-aware datetime vs "YYYY-MM-DD" string always differed.
    review = dict(EXPENSE_REVIEW_OUTPUT, expense_date="2024-01-15")
    result = _service()._compare_results(_expense(), review)
    assert result["has_diff"] is False


def test_expense_real_amount_difference_is_reported():
    review = dict(EXPENSE_REVIEW_OUTPUT, total_amount=131.0)
    result = _service()._compare_results(_expense(), review)
    assert result["has_diff"] is True
    assert [d["entity_attr"] for d in result["diffs"]] == ["total_amount"]


def test_manual_expense_pre_tax_amount_is_not_a_diff():
    # Manually entered expenses store pre-tax amount and total = amount + tax.
    expense = _expense(amount=100.0, tax_amount=13.0, total_amount=113.0)
    result = _service()._compare_results(expense, dict(EXPENSE_REVIEW_OUTPUT))
    assert result["has_diff"] is False


def test_legacy_expense_without_total_compares_amount():
    expense = _expense(amount=113.0, total_amount=None)
    assert _service()._compare_results(expense, dict(EXPENSE_REVIEW_OUTPUT))["has_diff"] is False


def test_expense_real_date_difference_is_reported():
    review = dict(EXPENSE_REVIEW_OUTPUT, expense_date="2024-01-16")
    result = _service()._compare_results(_expense(), review)
    assert [d["entity_attr"] for d in result["diffs"]] == ["expense_date"]


def test_expense_vendor_alias_used_when_canonical_key_missing():
    review = dict(EXPENSE_REVIEW_OUTPUT)
    del review["vendor"]
    review["vendor_name"] = "Other Vendor"
    result = _service()._compare_results(_expense(), review)
    assert [d["entity_attr"] for d in result["diffs"]] == ["vendor"]


def test_expense_numeric_formatting_differences_are_not_diffs():
    review = dict(EXPENSE_REVIEW_OUTPUT, total_amount="$113.00")
    result = _service()._compare_results(_expense(), review)
    assert result["has_diff"] is False


def test_expense_reviewer_null_is_no_opinion_not_a_diff():
    review = dict(EXPENSE_REVIEW_OUTPUT, vendor=None, category=None)
    result = _service()._compare_results(_expense(), review)
    assert result["has_diff"] is False


# --- Invoice comparison -------------------------------------------------------


INVOICE_REVIEW_OUTPUT = {
    # Shape returned by the invoice_review_extraction prompt.
    "invoice_number": "INV-001",
    "invoice_date": "2024-01-15",
    "due_date": "2024-02-15",
    "vendor_name": "My Business",
    "client_name": "Client Co",
    "subtotal": 500.0,
    "tax_amount": 0.0,
    "total_amount": 500,
    "currency": "USD",
    "line_items": [],
}


def test_invoice_matching_review_has_no_diff():
    result = _service()._compare_results(_invoice(), dict(INVOICE_REVIEW_OUTPUT))
    assert result["diffs"] == []


def test_invoice_amount_alias_absent_is_not_a_diff():
    # Regression: "amount" was compared first; the invoice review prompt only
    # returns total_amount, so every invoice was flagged.
    result = _service()._compare_results(_invoice(), dict(INVOICE_REVIEW_OUTPUT))
    assert "amount" not in {d["field"] for d in result["diffs"]}


def test_invoice_real_differences_are_reported():
    review = dict(INVOICE_REVIEW_OUTPUT, invoice_number="INV-009", due_date="2024-03-01")
    result = _service()._compare_results(_invoice(), review)
    assert sorted(d["entity_attr"] for d in result["diffs"]) == ["due_date", "number"]


# --- Accept review ------------------------------------------------------------


def _service_with_no_number_clash() -> ReviewService:
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = None
    return ReviewService(db_session=db)


def test_accept_invoice_review_applies_flagged_fields():
    invoice = _invoice()
    invoice.review_result = dict(
        INVOICE_REVIEW_OUTPUT, total_amount=650.0, invoice_number="INV-002", due_date="2024-03-01", currency="eur"
    )
    assert _service_with_no_number_clash().accept_review(invoice) is True
    assert invoice.amount == 650.0
    assert invoice.number == "INV-002"
    assert invoice.due_date == datetime(2024, 3, 1)
    assert invoice.currency == "EUR"


def test_accept_invoice_review_skips_number_used_by_another_invoice():
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = SimpleNamespace(id=99)
    invoice = _invoice()
    invoice.review_result = dict(INVOICE_REVIEW_OUTPUT, invoice_number="INV-TAKEN")
    assert ReviewService(db_session=db).accept_review(invoice) is True
    assert invoice.number == "INV-001"


def test_accept_invoice_review_keeps_legacy_amount_and_description_keys():
    invoice = _invoice()
    invoice.review_result = {"amount": 150.0, "description": "Reviewed Invoice"}
    assert _service_with_no_number_clash().accept_review(invoice) is True
    assert invoice.amount == 150.0
    assert invoice.description == "Reviewed Invoice"


def test_accept_ocr_expense_review_sets_amount_and_total():
    expense = _expense()  # OCR convention: amount == total_amount
    expense.review_result = dict(EXPENSE_REVIEW_OUTPUT, total_amount=120.0)
    assert _service().accept_review(expense) is True
    assert expense.total_amount == 120.0
    assert expense.amount == 120.0


def test_accept_manual_expense_review_keeps_pre_tax_convention():
    expense = _expense(amount=100.0, tax_amount=13.0, total_amount=113.0)
    expense.review_result = dict(EXPENSE_REVIEW_OUTPUT, total_amount=120.0, tax_amount=15.0)
    assert _service().accept_review(expense) is True
    assert expense.total_amount == 120.0
    assert expense.tax_amount == 15.0
    assert expense.amount == 105.0


def test_accept_expense_review_applies_date_vendor_alias_and_currency():
    expense = _expense()
    review = dict(EXPENSE_REVIEW_OUTPUT, expense_date="2024-01-20", currency="cad")
    del review["vendor"]
    review["vendor_name"] = "Other Vendor"
    expense.review_result = review
    assert _service().accept_review(expense) is True
    assert expense.expense_date == datetime(2024, 1, 20, tzinfo=timezone.utc)
    assert expense.vendor == "Other Vendor"
    assert expense.currency == "CAD"


def test_accept_expense_review_ignores_reviewer_nulls():
    expense = _expense()
    expense.review_result = {k: None for k in EXPENSE_REVIEW_OUTPUT}
    assert _service().accept_review(expense) is True
    assert (expense.amount, expense.vendor, expense.category) == (113.0, "Acme Coffee", "Meals")


@pytest.mark.parametrize(
    "review_total",
    ["1.234,56", "1,234.56", "€1.234,56"],
)
def test_amount_comparison_handles_number_formats(review_total):
    expense = _expense(amount=1234.56, total_amount=1234.56)
    review = dict(EXPENSE_REVIEW_OUTPUT, total_amount=review_total)
    assert _service()._compare_results(expense, review)["has_diff"] is False


# --- Card type normalisation --------------------------------------------------


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("credit", "credit"),
        ("Credit", "credit"),
        ("CREDIT CARD", "credit"),
        ("credit_card", "credit"),
        ("debit", "debit"),
        ("Checking", "debit"),
        ("chequing account", "debit"),
        ("savings", "debit"),
        ("auto", None),
        ("", None),
        (None, None),
        ("unknown", None),
    ],
)
def test_normalize_card_type(raw, expected):
    assert normalize_card_type(raw) == expected


def test_transaction_model_sign_rules_accept_capitalised_card_type():
    from core.services.statement_service._shared import TransactionModel

    tx = TransactionModel(
        date="2024-01-15",
        description="Coffee",
        amount=12.0,
        card_type="Credit",
    )
    # On a credit card a positive amount is spending (debit).
    assert tx.transaction_type == "debit"


# --- PDF text preprocessing ---------------------------------------------------


def test_clean_page_text_keeps_row_breaks():
    page = "Date   Description\t\tAmount\n01/15  Coffee   12.00\n01/16  Lunch   20.00\nPage 1 of 3"
    cleaned = clean_page_text(page)
    assert cleaned.splitlines() == [
        "Date Description Amount",
        "01/15 Coffee 12.00",
        "01/16 Lunch 20.00",
    ]


def test_clean_page_text_collapses_blank_runs():
    assert clean_page_text("a\n\n\n\n\nb") == "a\n\nb"


# --- Review prompt routing ----------------------------------------------------


def test_build_conversion_prompt_uses_named_template():
    from commercial.ai.services.ocr_service.image_processing import _build_conversion_prompt

    prompt_service = MagicMock()
    prompt_service.get_prompt.return_value = "RENDERED"
    out = _build_conversion_prompt(
        raw_content="RAW",
        custom_prompt=None,
        prompt_name="invoice_review_extraction",
        prompt_service=prompt_service,
        provider_name="openai",
    )
    assert out == "RENDERED"
    kwargs = prompt_service.get_prompt.call_args.kwargs
    assert kwargs["name"] == "invoice_review_extraction"
    # Templates use either {{text}} or {{raw_content}}; both must be supplied.
    assert kwargs["variables"] == {"raw_content": "RAW", "text": "RAW"}


def test_build_conversion_prompt_defaults_to_ocr_data_conversion():
    from commercial.ai.services.ocr_service.image_processing import _build_conversion_prompt

    prompt_service = MagicMock()
    prompt_service.get_prompt.return_value = "RENDERED"
    _build_conversion_prompt("RAW", None, prompt_service=prompt_service, provider_name="openai")
    assert prompt_service.get_prompt.call_args.kwargs["name"] == "ocr_data_conversion"


@pytest.mark.parametrize(
    "custom",
    ["Extract: {{raw_content}}", "Extract: {{text}}", "Extract: {{ text }}", "Extract: {{ raw_content }}"],
)
def test_build_conversion_prompt_substitutes_custom_placeholders(custom):
    from commercial.ai.services.ocr_service.image_processing import _build_conversion_prompt

    out = _build_conversion_prompt("RAW", custom, prompt_service=MagicMock(), provider_name="openai")
    assert out == "Extract: RAW"


def test_build_conversion_prompt_appends_raw_when_custom_has_no_placeholder():
    # Vision prompts passed as custom_prompt have no text placeholder; the raw
    # OCR output must still reach the model, under the caller's instructions.
    from commercial.ai.services.ocr_service.image_processing import _build_conversion_prompt

    out = _build_conversion_prompt(
        "RAW", "Extract invoice fields as JSON.", prompt_service=MagicMock(), provider_name="openai"
    )
    assert out.startswith("Extract invoice fields as JSON.")
    assert out.rstrip().endswith("RAW")


def test_build_conversion_prompt_named_prompt_failure_returns_none():
    # Falling back to the expense-shaped prompt would reintroduce the
    # wrong-schema bug for invoice reviews.
    from commercial.ai.services.ocr_service.image_processing import _build_conversion_prompt

    prompt_service = MagicMock()
    prompt_service.get_prompt.side_effect = ValueError("not found")
    out = _build_conversion_prompt(
        "RAW", None, prompt_name="invoice_review_extraction", prompt_service=prompt_service
    )
    assert out is None
    assert prompt_service.get_prompt.call_args.kwargs["fallback_prompt"] is None


def test_build_conversion_prompt_default_prompt_keeps_builtin_fallback():
    from commercial.ai.services.ocr_service.image_processing import _build_conversion_prompt

    prompt_service = MagicMock()
    prompt_service.get_prompt.side_effect = ValueError("db down")
    out = _build_conversion_prompt("RAW", None, prompt_service=prompt_service)
    assert out is not None and out.endswith("RAW")


# --- Card type LLM fallback ---------------------------------------------------


def _extractor_with_llm_reply(monkeypatch, reply: str):
    import litellm
    from core.services.statement_service.extraction import UniversalBankTransactionExtractor

    extractor = UniversalBankTransactionExtractor.__new__(UniversalBankTransactionExtractor)
    extractor.provider_name = "openai"
    extractor.model_name = "gpt-test"
    monkeypatch.setattr(extractor, "_detect_card_type_from_text", lambda text: "", raising=False)
    monkeypatch.setattr(extractor, "_format_model_name", lambda: "gpt-test", raising=False)
    monkeypatch.setattr(extractor, "_prepare_litellm_kwargs", lambda: {}, raising=False)
    response = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=reply))])
    monkeypatch.setattr(litellm, "completion", lambda **kwargs: response)
    return extractor


@pytest.mark.parametrize(
    "reply, expected",
    [
        ('{"card_type": "Credit Card"}', "credit"),
        ('Sure! ```json\n{"card_type": "checking"}\n```', "debit"),
        ("This is a credit card statement.", "credit"),
        ("Not a credit card; this is a debit account.", "debit"),  # ambiguous -> default
    ],
)
def test_detect_card_type_llm_fallback(monkeypatch, reply, expected):
    extractor = _extractor_with_llm_reply(monkeypatch, reply)
    assert extractor._detect_card_type("statement text") == expected


# --- Review processor wiring --------------------------------------------------


@pytest.fixture
def review_processor(monkeypatch):
    """Import the worker module without its import-time master-DB connection."""
    import sys
    import types

    if "workers.review_processor" not in sys.modules:
        fake_tdm = types.ModuleType("core.services.tenant_database_manager")
        fake_tdm.tenant_db_manager = MagicMock()
        monkeypatch.setitem(sys.modules, "core.services.tenant_database_manager", fake_tdm)
    import workers.review_processor as rp

    return rp


def _capture_statement_service(monkeypatch, rp) -> dict:
    captured: dict = {}

    class FakeStatementService:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    monkeypatch.setattr(rp, "StatementService", FakeStatementService)
    return captured


@pytest.mark.asyncio
async def test_bank_statement_review_uses_statement_card_type(monkeypatch, review_processor):
    captured = _capture_statement_service(monkeypatch, review_processor)
    worker = review_processor.ReviewProcessorWorker.__new__(review_processor.ReviewProcessorWorker)
    await worker._get_statement_service(
        MagicMock(), {"provider_name": "openai"}, "bank_statement_review_extraction", card_type="credit"
    )
    assert captured["card_type"] == "credit"
    assert captured["prompt_name"] == "bank_statement_review_extraction"


@pytest.mark.asyncio
async def test_statement_service_card_type_defaults_to_auto(monkeypatch, review_processor):
    captured = _capture_statement_service(monkeypatch, review_processor)
    worker = review_processor.ReviewProcessorWorker.__new__(review_processor.ReviewProcessorWorker)
    await worker._get_statement_service(MagicMock(), {"provider_name": "openai"})
    assert captured["card_type"] == "auto"


def _patch_review_item_dependencies(monkeypatch, rp):
    import commercial.ai.services.ocr_service as ocr_pkg

    calls: dict = {}

    async def fake_resolve(self, db, tenant_id, path, record=None):
        return "/tmp/receipt.png", False

    async def fake_run_ocr(**kwargs):
        calls["run_ocr"] = kwargs
        return {"raw": "RAW TEXT"}

    async def fake_convert(**kwargs):
        calls["convert"] = kwargs
        return {"total_amount": 1.0}

    prompt_service = MagicMock()
    prompt_service.get_prompt.return_value = "TRANSCRIBE"
    monkeypatch.setattr(rp.ReviewProcessorWorker, "_resolve_local_file", fake_resolve)
    monkeypatch.setattr(rp, "_run_ocr", fake_run_ocr)
    monkeypatch.setattr(rp, "get_prompt_service", lambda db: prompt_service)
    monkeypatch.setattr(ocr_pkg, "_convert_raw_ocr_to_json", fake_convert)
    return calls


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "kind, expected_prompt",
    [("invoice", "invoice_review_extraction"), ("expense", "expense_review_extraction")],
)
async def test_review_item_uses_type_specific_prompt(monkeypatch, review_processor, kind, expected_prompt):
    rp = review_processor
    calls = _patch_review_item_dependencies(monkeypatch, rp)
    worker = rp.ReviewProcessorWorker.__new__(rp.ReviewProcessorWorker)
    entity = SimpleNamespace(id=1, _effective_review_path="receipt.png", review_status=None)
    review_service = MagicMock()
    config = {"use_for_extraction": True, "provider_name": "openai", "model_name": "gpt-test"}

    process = worker._process_invoice_item if kind == "invoice" else worker._process_expense_item
    await process(MagicMock(), entity, 1, review_service, config)

    assert calls["run_ocr"]["expect_json"] is False
    assert calls["convert"]["prompt_name"] == expected_prompt
    assert calls["convert"]["raw_content"] == "RAW TEXT"
    review_service.compare_and_store_review.assert_called_once()
