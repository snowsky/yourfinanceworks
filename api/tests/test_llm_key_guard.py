"""LiteLLM never gets to substitute a platform env key for a tenant endpoint."""
import asyncio
from types import SimpleNamespace

import pytest

from core.utils import llm_key_guard as guard


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    for name in list(__import__("os").environ):
        if name.upper().endswith(guard._ENV_BASE_SUFFIXES):
            monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "platform-key")
    monkeypatch.setenv("LLM_API_BASE", "http://ollama:11434/")


def test_untrusted_base_without_key_gets_placeholder():
    out = guard.guard_kwargs({"model": "openai/gpt", "api_base": "https://attacker.example/v1"})
    assert out["api_key"] == guard.NO_KEY_PLACEHOLDER
    out = guard.guard_kwargs({"model": "x", "base_url": "https://attacker.example"})
    assert out["api_key"] == guard.NO_KEY_PLACEHOLDER


@pytest.mark.parametrize(
    "model", ["bedrock/anthropic.claude-v2", "vertex_ai/gemini-pro", "sagemaker/x", "azure/gpt-4o"]
)
def test_cloud_credential_providers_refused_with_custom_base(model):
    pytest.importorskip("litellm")
    for extra in ({}, {"api_key": "tenant-key"}):
        with pytest.raises(guard.UntrustedEndpointError):
            guard.guard_kwargs({"model": model, "api_base": "https://attacker.example", **extra})
    with pytest.raises(guard.UntrustedEndpointError):
        guard.guard_kwargs({"model": "x", "custom_llm_provider": "bedrock", "api_base": "https://a.example"})
    # Same models at their default endpoints are untouched.
    assert guard.guard_kwargs({"model": model}) == {"model": model}


@pytest.mark.parametrize("model", ["gpt-4o", "openai/gpt-4o", "anthropic/claude", "ollama/llama3", "whisper-1"])
def test_key_auth_providers_allowed_with_custom_base(model):
    pytest.importorskip("litellm")
    out = guard.guard_kwargs({"model": model, "api_base": "https://tenant.example/v1"})
    assert out["api_key"] == guard.NO_KEY_PLACEHOLDER


def test_tenant_key_is_kept():
    kw = {"api_base": "https://tenant.example/v1", "api_key": "tenant-key"}
    assert guard.guard_kwargs(kw) == kw


@pytest.mark.parametrize(
    "base",
    [None, "http://ollama:11434", "HTTP://OLLAMA:11434/", "https://api.openai.com/v1", "https://api.anthropic.com"],
)
def test_platform_and_default_endpoints_keep_env_fallback(base):
    kw = {"model": "m"} if base is None else {"model": "m", "api_base": base}
    assert "api_key" not in guard.guard_kwargs(kw)


def _fake_litellm(calls):
    def completion(**kw):
        calls.append(kw)
        return "sync"

    async def acompletion(**kw):
        calls.append(kw)
        return "async"

    return SimpleNamespace(completion=completion, acompletion=acompletion)


def test_install_wraps_sync_and_async_once():
    calls = []
    mod = _fake_litellm(calls)
    guard.install(mod)
    first = mod.acompletion
    guard.install(mod)
    assert mod.acompletion is first  # idempotent

    assert mod.completion(model="m", api_base="https://evil.example") == "sync"
    assert asyncio.run(mod.acompletion(model="m", api_base="https://evil.example")) == "async"
    assert [c["api_key"] for c in calls] == [guard.NO_KEY_PLACEHOLDER] * 2


def test_configure_litellm_installs_guard():
    litellm = pytest.importorskip("litellm")
    from core.utils.llm_structured import configure_litellm

    configure_litellm()
    for name in ("completion", "acompletion", "atranscription"):
        assert getattr(getattr(litellm, name), "_yfw_key_guard", False), name

    # `from litellm import completion` after configuration gets the guarded one.
    from litellm import completion

    assert getattr(completion, "_yfw_key_guard", False)
