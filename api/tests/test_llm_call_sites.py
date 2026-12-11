"""Call-site tests for the shared structured-LLM helper (no network, no DB).

python -m pytest tests/test_llm_call_sites.py --noconftest
"""
import sys
import types
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from core.utils import llm_structured as ls


def _response(text: str) -> SimpleNamespace:
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=text))])


@pytest.fixture
def fake_acompletion(monkeypatch):
    """Capture kwargs sent through core.utils.llm_structured."""
    state = {"reply": "{}", "calls": []}

    async def fake(**kwargs):
        state["calls"].append(kwargs)
        return _response(state["reply"])

    monkeypatch.setattr(ls, "_acompletion", fake)
    return state


# --- batch classifier -----------------------------------------------------------


@pytest.mark.parametrize(
    "reply, expected",
    [
        ("invoice", "invoice"),
        ("Invoice.", "invoice"),
        ("statements", "statement"),
        ("receipt", "expense"),
        ("expense (a receipt, not an invoice)", "expense"),
        ("I am not sure", None),
        ("", None),
    ],
)
def test_parse_document_type(reply, expected):
    from commercial.batch_processing.services.classification import _parse_document_type

    assert _parse_document_type(reply) == expected


@pytest.mark.asyncio
async def test_batch_classifier_routes_ollama_with_prefix(fake_acompletion):
    from commercial.batch_processing.services.classification import BatchClassificationMixin

    fake_acompletion["reply"] = "statement"
    result = await BatchClassificationMixin()._classify_text_with_llm(
        "Opening balance ...", {"provider_name": "ollama", "model_name": "llama3.2", "provider_url": "http://o:11434"}
    )
    sent = fake_acompletion["calls"][0]
    assert result == "statement"
    # Regression: the bare model name could not be routed by LiteLLM.
    assert sent["model"] == "ollama/llama3.2"
    assert sent["num_ctx"] == ls.ollama_num_ctx()
    assert sent["api_base"] == "http://o:11434"


@pytest.mark.asyncio
async def test_batch_classifier_reasoning_model_gets_budget(fake_acompletion):
    from commercial.batch_processing.services.classification import BatchClassificationMixin

    fake_acompletion["reply"] = "invoice"
    await BatchClassificationMixin()._classify_text_with_llm("text", {"provider_name": "openai", "model_name": "gpt-5-mini"})
    sent = fake_acompletion["calls"][0]
    assert sent["max_completion_tokens"] >= ls.REASONING_MIN_COMPLETION_TOKENS
    assert "max_tokens" not in sent


# --- email classification ---------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "reply, is_expense",
    [
        ('{"is_expense": "false", "confidence": 0.9, "reasoning": "newsletter"}', False),
        ('{"is_expense": true, "confidence": "0.8", "reasoning": "receipt"}', True),
        ('```json\n{"is_expense": "yes", "confidence": 2}\n```', True),
    ],
)
async def test_email_classification_coerces_is_expense(fake_acompletion, reply, is_expense):
    from commercial.ai_expense.services.email_classification_service import EmailClassificationService

    fake_acompletion["reply"] = reply
    service = EmailClassificationService.__new__(EmailClassificationService)
    result = await service._call_llm_for_classification("Classify. Respond with JSON.", {"provider_name": "openai", "model_name": "gpt-4o-mini"})
    assert result["is_expense"] is is_expense
    assert 0.0 <= result["confidence"] <= 1.0
    assert fake_acompletion["calls"][0]["response_format"] == {"type": "json_object"}


@pytest.mark.asyncio
async def test_email_classification_unparseable_reply_is_not_expense(fake_acompletion):
    from commercial.ai_expense.services.email_classification_service import EmailClassificationService

    fake_acompletion["reply"] = "Sorry, I can't classify this."
    service = EmailClassificationService.__new__(EmailClassificationService)
    result = await service._call_llm_for_classification("JSON please", {"provider_name": "openai", "model_name": "gpt-4o"})
    assert result["is_expense"] is False
    assert result["confidence"] == 0.0


# --- assistant action extractor -----------------------------------------------------


@pytest.fixture
def actions():
    """Load action_handlers by path: importing the routers package pulls in the DB."""
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "commercial/ai/routers/action_handlers.py"
    spec = importlib.util.spec_from_file_location("tested_action_handlers", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.asyncio
async def test_action_extractor_tolerates_prose_and_fences(fake_acompletion, actions):
    fake_acompletion["reply"] = (
        'Sure, here is the action:\n```json\n{"action": "create_client", "params": {"name": "Acme"}}\n```'
    )
    db = MagicMock()
    cfg = SimpleNamespace(provider_name="anthropic", model_name="claude-haiku-5-5", api_key="k", provider_url=None)
    result = await actions._extract_onboarding_action("create a client named Acme", cfg, db)
    assert result == {"action": "create_client", "params": {"name": "Acme"}}
    # Tenant connection is released before the model call.
    db.rollback.assert_called_once()
    assert fake_acompletion["calls"][0]["model"] == "anthropic/claude-haiku-5-5"


@pytest.mark.asyncio
async def test_action_extractor_gpt5_does_not_send_temperature(fake_acompletion, actions):
    fake_acompletion["reply"] = '{"action": null, "params": {}}'
    cfg = SimpleNamespace(provider_name="openai", model_name="gpt-5", api_key=None, provider_url=None)
    assert await actions._extract_onboarding_action("how do I add a client?", cfg, None) is None
    assert "temperature" not in fake_acompletion["calls"][0]


# --- OCR second-pass conversion -------------------------------------------------------


@pytest.mark.asyncio
async def test_ocr_conversion_ollama_uses_json_format_and_num_ctx(monkeypatch):
    from commercial.ai.services.ocr_service import image_processing as ip

    captured = {}

    class FakeClient:
        def __init__(self, host=None):
            captured["host"] = host

        def chat(self, **kwargs):
            captured.update(kwargs)
            return {"message": {"content": '{"total_amount": 5}'}}

    monkeypatch.setitem(sys.modules, "ollama", types.SimpleNamespace(Client=FakeClient))
    result = await ip._convert_raw_ocr_to_json(
        "RAW", "llama3.2", "ollama", {"base_url": "http://o:11434"}, None, custom_prompt="Convert to JSON: {{text}}",
    )
    assert result == {"total_amount": 5}
    assert captured["format"] == "json"
    assert captured["options"]["num_ctx"] == ls.ollama_num_ctx()
    assert captured["options"]["temperature"] == 0.0


@pytest.mark.asyncio
async def test_ocr_conversion_litellm_sets_temperature_and_json_mode(monkeypatch):
    import litellm

    from commercial.ai.services.ocr_service import image_processing as ip

    captured = {}

    def fake_completion(**kwargs):
        captured.update(kwargs)
        return _response('{"invoice_number": "A1"}')

    monkeypatch.setattr(litellm, "completion", fake_completion)
    result = await ip._convert_raw_ocr_to_json(
        "RAW", "gpt-4o-mini", "openai", {"api_key": "k"}, None, custom_prompt="Return JSON for: {{text}}",
    )
    assert result == {"invoice_number": "A1"}
    assert captured["temperature"] == 0.0
    assert captured["response_format"] == {"type": "json_object"}


# --- statement extractor ---------------------------------------------------------------


def _extractor(provider: str, model: str):
    from core.services.statement_service.extraction import UniversalBankTransactionExtractor

    extractor = UniversalBankTransactionExtractor.__new__(UniversalBankTransactionExtractor)
    extractor.provider_name = provider
    extractor.model_name = model
    return extractor


def test_statement_sampling_ollama_has_num_ctx():
    sampling = _extractor("ollama", "llama3.2")._sampling(8000, 0.1)
    assert sampling["num_ctx"] == ls.ollama_num_ctx()
    assert sampling["max_tokens"] == 8000


def test_statement_sampling_reasoning_drops_temperature():
    sampling = _extractor("openai", "o3-mini")._sampling(200, 0.0, json_mode=True, messages=[{"role": "user", "content": "json"}])
    assert "temperature" not in sampling
    assert sampling["max_completion_tokens"] >= ls.REASONING_MIN_COMPLETION_TOKENS
    assert sampling["response_format"] == {"type": "json_object"}


# --- anomaly forensic audit -------------------------------------------------------------


@pytest.mark.asyncio
async def test_anomaly_audit_parses_fenced_json_and_sets_temperature(monkeypatch):
    import litellm

    from commercial.anomaly_detection import base

    captured = {}

    async def fake_acompletion(**kwargs):
        captured.update(kwargs)
        return _response('Result:\n```json\n{"is_phantom": false, "risk_level": "low"}\n```')

    monkeypatch.setattr(litellm, "acompletion", fake_acompletion)
    fake_prompt_service = MagicMock()
    fake_prompt_service.return_value.get_prompt.return_value = "Audit this vendor. Return JSON."
    monkeypatch.setattr(
        "commercial.prompt_management.services.prompt_service.PromptService", fake_prompt_service
    )
    # BaseAnomalyRule is abstract; the helper doesn't use instance state.
    result = await base.BaseAnomalyRule._run_ai_audit(
        SimpleNamespace(), MagicMock(), "forensic_auditor_phantom_vendor", {},
        {"provider_name": "ollama", "model_name": "llama3.2"},
    )
    assert result == {"is_phantom": False, "risk_level": "low"}
    assert captured["temperature"] == 0.0
    assert captured["num_ctx"] == ls.ollama_num_ctx()
