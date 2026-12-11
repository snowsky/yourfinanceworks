"""Unit tests for the shared structured-LLM-call helper.

Pure unit tests (no network): python -m pytest tests/test_llm_structured.py --noconftest
"""
from types import SimpleNamespace

import pytest

from core.utils import llm_structured as ls


# --- model naming -------------------------------------------------------------


@pytest.mark.parametrize(
    "provider, model, expected",
    [
        ("ollama", "llama3.2", "ollama/llama3.2"),
        ("ollama", "ollama/llama3.2", "ollama/llama3.2"),  # already prefixed
        ("Ollama", "qwen2.5:7b", "ollama/qwen2.5:7b"),
        ("openai", "gpt-4o-mini", "gpt-4o-mini"),
        ("anthropic", "claude-haiku-5-5", "anthropic/claude-haiku-5-5"),
        ("anthropic", "anthropic/claude-haiku-5-5", "anthropic/claude-haiku-5-5"),
        ("openrouter", "meta/llama", "openrouter/meta/llama"),
        # Matches chat.py: LiteLLM has no "google/" provider prefix.
        ("google", "gemini-2.0-flash", "gemini-2.0-flash"),
        (None, "gpt-4o", "gpt-4o"),
    ],
)
def test_litellm_model_name(provider, model, expected):
    assert ls.litellm_model_name(provider, model) == expected


# --- num_ctx ------------------------------------------------------------------


def test_ollama_num_ctx_default(monkeypatch):
    monkeypatch.delenv("OLLAMA_NUM_CTX", raising=False)
    assert ls.ollama_num_ctx() == 16384


@pytest.mark.parametrize("raw, expected", [("8192", 8192), ("  32768 ", 32768), ("abc", 16384), ("0", 16384), ("-5", 16384)])
def test_ollama_num_ctx_env_override(monkeypatch, raw, expected):
    monkeypatch.setenv("OLLAMA_NUM_CTX", raw)
    assert ls.ollama_num_ctx() == expected


# --- kwargs building ----------------------------------------------------------


def _msgs(text="Return JSON."):
    return [{"role": "user", "content": text}]


def test_build_kwargs_ollama_sets_num_ctx_json_mode_and_base(monkeypatch):
    monkeypatch.delenv("OLLAMA_NUM_CTX", raising=False)
    kw = ls.build_completion_kwargs(
        provider_name="ollama", model_name="llama3.2", messages=_msgs(),
        api_base="http://host:11434", max_tokens=300, temperature=0.0, json_mode=True,
    )
    assert kw["model"] == "ollama/llama3.2"
    assert kw["num_ctx"] == 16384
    assert kw["response_format"] == {"type": "json_object"}
    assert kw["api_base"] == "http://host:11434"
    assert kw["temperature"] == 0.0
    assert kw["max_tokens"] == 300


def test_build_kwargs_openai_json_mode_requires_json_in_prompt():
    # OpenAI rejects json_object mode unless the messages mention JSON.
    with_json = ls.build_completion_kwargs(
        provider_name="openai", model_name="gpt-4o-mini", messages=_msgs("Reply in JSON"), json_mode=True,
    )
    without = ls.build_completion_kwargs(
        provider_name="openai", model_name="gpt-4o-mini", messages=_msgs("Reply in one word"), json_mode=True,
    )
    assert with_json["response_format"] == {"type": "json_object"}
    assert "response_format" not in without
    assert "num_ctx" not in with_json


def test_build_kwargs_anthropic_has_no_json_mode():
    kw = ls.build_completion_kwargs(
        provider_name="anthropic", model_name="claude-haiku-5-5", messages=_msgs(), json_mode=True,
    )
    assert "response_format" not in kw
    assert kw["model"] == "anthropic/claude-haiku-5-5"


@pytest.mark.parametrize("model", ["gpt-5-mini", "o3-mini", "o4-mini", "o1"])
def test_build_kwargs_reasoning_model_budget(model):
    # Small max_tokens are consumed by reasoning tokens -> empty content.
    kw = ls.build_completion_kwargs(
        provider_name="openai", model_name=model, messages=_msgs(), max_tokens=10, temperature=0.0,
    )
    assert "temperature" not in kw
    assert "max_tokens" not in kw
    assert kw["max_completion_tokens"] >= ls.REASONING_MIN_COMPLETION_TOKENS
    assert kw["reasoning_effort"] == "low"


def test_build_kwargs_non_reasoning_keeps_small_budget():
    kw = ls.build_completion_kwargs(
        provider_name="openai", model_name="gpt-4o-mini", messages=_msgs(), max_tokens=10, temperature=0.1,
    )
    assert kw["max_tokens"] == 10
    assert kw["temperature"] == 0.1
    assert "reasoning_effort" not in kw


@pytest.mark.parametrize("provider", ["anthropic", "google"])
def test_build_kwargs_does_not_forward_auto_filled_public_api_base(provider):
    # AIConfigService fills provider_url with the public endpoint for these;
    # chat.py never forwards it, and LiteLLM builds those URLs itself.
    kw = ls.build_completion_kwargs(
        provider_name=provider, model_name="m", messages=_msgs(), api_key="k", api_base="https://api.example.com",
    )
    assert "api_base" not in kw
    assert kw["api_key"] == "k"


@pytest.mark.parametrize("provider", ["openai", "ollama", "custom", "openrouter"])
def test_build_kwargs_forwards_api_base(provider):
    kw = ls.build_completion_kwargs(provider_name=provider, model_name="m", messages=_msgs(), api_base="http://h")
    assert kw["api_base"] == "http://h"


def test_build_kwargs_skips_empty_credentials_and_adds_timeout():
    kw = ls.build_completion_kwargs(
        provider_name="openai", model_name="gpt-4o-mini", messages=_msgs(), api_key=None, api_base="", timeout=60,
    )
    assert "api_key" not in kw and "api_base" not in kw
    assert kw["timeout"] == 60


def test_build_kwargs_from_config_dict_and_object():
    cfg = {"provider_name": "ollama", "model_name": "m", "api_key": "k", "provider_url": "http://x"}
    kw = ls.build_completion_kwargs_from_config(cfg, _msgs(), max_tokens=50)
    assert kw["model"] == "ollama/m" and kw["api_key"] == "k" and kw["api_base"] == "http://x"
    obj = SimpleNamespace(**cfg)
    assert ls.build_completion_kwargs_from_config(obj, _msgs(), max_tokens=50) == kw


# --- parsing ------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        '{"a": 1}',
        'Here you go:\n```json\n{"a": 1}\n```',
        "```\n{\"a\": 1}\n```",
        'Sure! {"a": 1} Hope that helps.',
    ],
)
def test_parse_json_object_lenient(text):
    assert ls.parse_json_object(text) == {"a": 1}


@pytest.mark.parametrize("text", ["", "no json here", "[1, 2, 3]", None])
def test_parse_json_object_returns_none(text):
    assert ls.parse_json_object(text) is None


def test_parse_json_object_truncated_reply_does_not_return_nested_fragment():
    # A reply cut off by max_tokens must not yield a line item as "the document".
    truncated = '{"invoice_number":"A1","items":[{"desc":"x","amount":5},{"desc":"y","am'
    assert ls.parse_json_object(truncated) is None


def test_parse_json_object_skips_non_json_braces_in_prose():
    text = 'Use the {placeholder} syntax. Result: {"a": {"b": 1}}'
    assert ls.parse_json_object(text) == {"a": {"b": 1}}


def test_parse_json_object_braces_inside_strings():
    assert ls.parse_json_object('{"note": "a } brace", "n": 1}') == {"note": "a } brace", "n": 1}


def test_parse_json_object_prefers_outermost_of_several():
    assert ls.parse_json_object('{"x": 1} and then {"y": {"z": 2}, "w": 3}') == {"y": {"z": 2}, "w": 3}


@pytest.mark.parametrize(
    "value, expected",
    [
        (True, True), (False, False), ("true", True), ("False", False), (" yes ", True),
        ("no", False), (1, True), (0, False), ("1", True), ("0", False),
        (None, None), ("maybe", None), (2, None),
    ],
)
def test_coerce_bool(value, expected):
    assert ls.coerce_bool(value) is expected


# --- response text ------------------------------------------------------------


def test_response_text_handles_object_and_dict_responses():
    obj = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=" hi "))])
    assert ls.response_text(obj) == "hi"
    assert ls.response_text({"choices": [{"message": {"content": "yo"}}]}) == "yo"
    assert ls.response_text(SimpleNamespace(choices=[])) == ""
    assert ls.response_text(SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=None))])) == ""


# --- end-to-end helper with a fake completion -----------------------------------


@pytest.mark.asyncio
async def test_structured_completion_parses_and_returns_raw(monkeypatch):
    captured = {}

    async def fake_acompletion(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content='```json\n{"ok": true}\n```'))])

    monkeypatch.setattr(ls, "_acompletion", fake_acompletion)
    parsed, raw = await ls.structured_completion(
        provider_name="ollama", model_name="m", messages=_msgs(), max_tokens=100,
    )
    assert parsed == {"ok": True}
    assert "```json" in raw
    assert captured["response_format"] == {"type": "json_object"}
    assert captured["num_ctx"] == ls.ollama_num_ctx()


@pytest.mark.asyncio
async def test_structured_completion_releases_db_connection(monkeypatch):
    async def fake_acompletion(**kwargs):
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="{}"))])

    class FakeDB:
        rolled_back = False

        def rollback(self):
            FakeDB.rolled_back = True

    monkeypatch.setattr(ls, "_acompletion", fake_acompletion)
    await ls.structured_completion(provider_name="openai", model_name="gpt-4o", messages=_msgs(), db=FakeDB())
    assert FakeDB.rolled_back is True


@pytest.mark.asyncio
async def test_structured_completion_unparseable_returns_none(monkeypatch):
    async def fake_acompletion(**kwargs):
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="I cannot help"))])

    monkeypatch.setattr(ls, "_acompletion", fake_acompletion)
    parsed, raw = await ls.structured_completion(provider_name="openai", model_name="gpt-4o", messages=_msgs())
    assert parsed is None and raw == "I cannot help"


def test_configure_litellm_sets_drop_params():
    import litellm

    litellm.drop_params = False
    ls.configure_litellm()
    assert litellm.drop_params is True


@pytest.mark.parametrize(
    "model, rejects",
    [
        ("claude-haiku-5-5", True),
        ("anthropic/claude-sonnet-5-5", True),
        ("claude-opus-5-5", True),
        ("claude-opus-4-8", True),
        ("claude-opus-4-7", True),
        ("claude-fable-5-2", True),
        ("anthropic.claude-opus-5-5", True),
        ("claude-sonnet-4-6", False),
        ("claude-haiku-4-5", False),
        ("claude-sonnet-4-5-20250929", False),
        ("claude-3-5-sonnet-20241022", False),
        ("gpt-4.1-mini", False),
        ("qwen3:8b", False),
    ],
)
def test_claude_rejects_sampling(model, rejects):
    from core.utils.llm_structured import claude_rejects_sampling

    assert claude_rejects_sampling(model) is rejects


def test_current_claude_gets_no_temperature_and_room_for_thinking():
    from core.utils.llm_structured import sampling_kwargs

    kwargs = sampling_kwargs(provider_name="anthropic", model_name="claude-haiku-5-5", max_tokens=10, temperature=0.0)
    assert "temperature" not in kwargs and "top_p" not in kwargs
    assert kwargs["max_tokens"] >= 2048
    legacy = sampling_kwargs(provider_name="anthropic", model_name="claude-sonnet-4-6", max_tokens=500, temperature=0.0)
    assert legacy == {"max_tokens": 500, "temperature": 0.0}
