"""Suggested/default AI models must be current IDs, not retired ones."""
import re

import pytest

from commercial.ai.schemas.ai_config import SUPPORTED_PROVIDERS
from commercial.ai.services.ai_config_service import AIConfigService

RETIRED = re.compile(r"claude-3|claude-2|gpt-4(?!\.1)|gpt-3\.5|vision-preview|gemini-pro|llama2")


def _all_suggested_ids():
    for info in SUPPORTED_PROVIDERS.values():
        yield info.default_model
        yield from info.models
    yield from AIConfigService.DEFAULT_MODELS.values()


def test_no_retired_model_is_suggested():
    stale = [m for m in _all_suggested_ids() if RETIRED.search(m)]
    assert stale == []


def test_defaults_are_listed_and_google_is_hidden():
    assert "google" not in SUPPORTED_PROVIDERS and "google" not in AIConfigService.DEFAULT_MODELS
    for info in SUPPORTED_PROVIDERS.values():
        assert info.default_model in info.models
    assert SUPPORTED_PROVIDERS["anthropic"].default_model == "claude-haiku-5-5"
    assert SUPPORTED_PROVIDERS["openai"].default_model == "gpt-5.4-mini"
    # The Ollama default must read images (receipt OCR); qwen3:8b is text-only.
    assert SUPPORTED_PROVIDERS["ollama"].default_model == "gemma4"


@pytest.mark.parametrize("model, keeps_temperature", [("claude-haiku-5-5", False), ("claude-sonnet-4-6", True), ("gpt-5.4-mini", False), ("gemma4", True)])
def test_model_parameters_temperature(model, keeps_temperature):
    params = AIConfigService.get_model_parameters(model, temperature=0.1)
    assert ("temperature" in params) is keeps_temperature
