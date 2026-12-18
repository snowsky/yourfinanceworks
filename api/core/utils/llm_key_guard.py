"""Stop LiteLLM from sending platform API keys to tenant-chosen endpoints.

When a call passes no ``api_key``, LiteLLM fills one in from the process
environment (``OPENAI_API_KEY``, ``ANTHROPIC_API_KEY``, ...). Tenant AI configs
carry their own ``provider_url``; if such a config has no key of its own, the
platform's key would be sent to whatever URL the tenant entered.

``install()`` wraps LiteLLM's public call functions. For a call with an
``api_base`` the platform did not configure:

- the model must resolve to a provider that authenticates with an API key
  (OpenAI-compatible, Anthropic, Gemini, Ollama, ...). Providers that sign in
  with ambient cloud credentials (Bedrock, Vertex, SageMaker, ...) would send
  a platform signature or access token to that URL, so they are refused;
- with no ``api_key``, an explicit placeholder key is sent instead.

Calls without ``api_base`` (provider default endpoints) and calls to
platform-configured bases are unchanged, so existing platform setups behave as
before.
"""

from __future__ import annotations

import functools
import inspect
import logging
import os
from typing import Any, Callable, Dict, FrozenSet, Optional

logger = logging.getLogger(__name__)

NO_KEY_PLACEHOLDER = "sk-no-key-configured"

# LiteLLM entry points that accept api_base/api_key.
_GUARDED_FUNCTIONS = (
    "completion",
    "acompletion",
    "transcription",
    "atranscription",
    "embedding",
    "aembedding",
    "text_completion",
    "atext_completion",
)

# Public endpoints of providers the platform supports. A tenant naming one of
# these is not pointing the platform key anywhere it wouldn't go anyway.
_PROVIDER_DEFAULT_BASES = (
    "https://api.openai.com/v1",
    "https://api.openai.com",
    "https://api.anthropic.com",
    "https://api.anthropic.com/v1",
    "https://generativelanguage.googleapis.com/v1beta",
    "https://openrouter.ai/api/v1",
)

_ENV_BASE_SUFFIXES = ("_API_BASE", "_BASE_URL", "_API_BASE_URL")

# Providers that authenticate only with the api_key argument (or its env
# fallback, which the placeholder blocks). Anything else is refused with an
# untrusted api_base. Azure is excluded: LiteLLM can also authenticate it with
# an Azure AD token from the environment, which a placeholder key doesn't stop.
KEY_AUTH_PROVIDERS = frozenset({
    "openai", "text-completion-openai", "custom_openai",
    "anthropic", "gemini", "ollama", "ollama_chat", "openrouter", "hosted_vllm",
    "lm_studio", "groq", "mistral", "deepseek", "together_ai", "xai",
})


class UntrustedEndpointError(ValueError):
    """An LLM call would send ambient platform credentials to a tenant endpoint."""


def _resolved_provider(kwargs: Dict[str, Any], api_base: str) -> Optional[str]:
    explicit = kwargs.get("custom_llm_provider")
    if explicit:
        return str(explicit).lower()
    model = kwargs.get("model")
    if not model:
        return None
    try:
        import litellm

        return litellm.get_llm_provider(model=model, api_base=api_base)[1]
    except Exception:
        # LiteLLM can't route it either: the call fails before any request.
        return None


def _normalize(url: str) -> str:
    return url.strip().rstrip("/").lower()


def trusted_bases() -> FrozenSet[str]:
    """Endpoints configured by the platform (environment) or provider defaults."""
    bases = {_normalize(u) for u in _PROVIDER_DEFAULT_BASES}
    for name, value in os.environ.items():
        if value and name.upper().endswith(_ENV_BASE_SUFFIXES):
            bases.add(_normalize(value))
    return frozenset(bases)


def guard_kwargs(kwargs: Dict[str, Any]) -> Dict[str, Any]:
    """Check a call's kwargs; add a placeholder key for keyless untrusted bases.

    Raises UntrustedEndpointError for cloud-credential providers with an
    untrusted base.
    """
    api_base: Optional[str] = kwargs.get("api_base") or kwargs.get("base_url")
    if not api_base:
        return kwargs
    if _normalize(str(api_base)) in trusted_bases():
        return kwargs
    provider = _resolved_provider(kwargs, str(api_base))
    if provider and provider.lower() not in KEY_AUTH_PROVIDERS:
        raise UntrustedEndpointError(
            f"Provider '{provider}' cannot be used with a custom endpoint URL"
        )
    if kwargs.get("api_key"):
        return kwargs
    logger.info("LLM call to a non-platform endpoint without an API key: sending a placeholder key")
    return {**kwargs, "api_key": NO_KEY_PLACEHOLDER}


def _wrap(fn: Callable) -> Callable:
    if getattr(fn, "_yfw_key_guard", False):
        return fn
    if inspect.iscoroutinefunction(fn):

        @functools.wraps(fn)
        async def async_wrapper(*args, **kwargs):
            return await fn(*args, **guard_kwargs(kwargs))

        async_wrapper._yfw_key_guard = True  # type: ignore[attr-defined]
        return async_wrapper

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        return fn(*args, **guard_kwargs(kwargs))

    wrapper._yfw_key_guard = True  # type: ignore[attr-defined]
    return wrapper


def install(litellm_module: Any = None) -> None:
    """Wrap LiteLLM's call functions in place. Safe to call more than once."""
    if litellm_module is None:
        import litellm as litellm_module

    for name in _GUARDED_FUNCTIONS:
        fn = getattr(litellm_module, name, None)
        if callable(fn):
            setattr(litellm_module, name, _wrap(fn))
