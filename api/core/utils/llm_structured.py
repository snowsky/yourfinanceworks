"""Shared helpers for one-shot LLM calls that must return structured output.

Every extraction/classification call site used to build its own LiteLLM
kwargs and its own JSON parser, and each got some of these wrong:

- the ``ollama/`` model prefix (missing -> LiteLLM can't route the call);
- Ollama's context window (never set -> the server default, often 2k-4k
  tokens, silently truncates the *front* of the prompt: the instructions);
- reasoning models (gpt-5 / o-series reject ``temperature`` and spend tiny
  ``max_tokens`` budgets on reasoning, returning empty content);
- JSON mode (unused where the provider supports it);
- parsing (bare ``json.loads`` fails on code fences and preambles).

This module centralises those rules. It depends only on LiteLLM so both
``core`` and ``commercial`` code can use it.
"""
from __future__ import annotations

import json
import logging
import re
import os
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

DEFAULT_OLLAMA_NUM_CTX = 16384
# Reasoning models count hidden reasoning tokens against the completion budget.
REASONING_MIN_COMPLETION_TOKENS = 2048

# Providers whose LiteLLM JSON mode is a plain, well-defined "json_object".
_JSON_MODE_PROVIDERS = {"openai", "azure", "ollama"}
# Providers whose model names go to LiteLLM without a "<provider>/" prefix.
# Matches commercial/ai/routers/chat.py (LiteLLM has no "google/" provider).
_UNPREFIXED_PROVIDERS = {"openai", "azure", "custom", "google", ""}
# AIConfigService fills provider_url with the public endpoint for these; chat.py
# never forwards it and LiteLLM builds those URLs itself.
_NO_API_BASE_PROVIDERS = {"anthropic", "google"}


def configure_litellm() -> None:
    """Process-wide LiteLLM settings. Safe to call more than once.

    ``drop_params`` makes LiteLLM drop parameters a model doesn't support
    (e.g. temperature on reasoning models) instead of failing the call.
    """
    try:
        import litellm

        litellm.drop_params = True
        # Never let LiteLLM substitute a platform env key for a tenant endpoint.
        from core.utils.llm_key_guard import install as install_key_guard

        install_key_guard(litellm)
    except ImportError:  # pragma: no cover - litellm is a hard dependency in the image
        logger.warning("LiteLLM not installed; skipping configuration")


def ollama_num_ctx() -> int:
    """Context window to request from Ollama (env ``OLLAMA_NUM_CTX``)."""
    raw = os.environ.get("OLLAMA_NUM_CTX", "").strip()
    try:
        value = int(raw)
    except ValueError:
        return DEFAULT_OLLAMA_NUM_CTX
    return value if value > 0 else DEFAULT_OLLAMA_NUM_CTX


def _provider(provider_name: Optional[str]) -> str:
    return (provider_name or "").strip().lower()


def litellm_model_name(provider_name: Optional[str], model_name: str) -> str:
    """Return the model string LiteLLM needs to route to ``provider_name``."""
    provider = _provider(provider_name)
    if provider in _UNPREFIXED_PROVIDERS:
        return model_name
    if model_name.lower().startswith(f"{provider}/"):
        return model_name
    return f"{provider}/{model_name}"


def is_reasoning_model(model_name: str) -> bool:
    base = model_name.lower().rsplit("/", 1)[-1]
    return base.startswith(("o1", "o3", "o4")) or "gpt-5" in base


def _mentions_json(messages: List[Dict[str, Any]]) -> bool:
    for message in messages:
        content = message.get("content")
        if isinstance(content, str) and "json" in content.lower():
            return True
        if isinstance(content, list):
            for block in content:
                if isinstance(block, dict) and "json" in str(block.get("text", "")).lower():
                    return True
    return False


_CLAUDE_MODEL_RE = re.compile(r"claude-(opus|sonnet|haiku|fable|mythos)-(\d+)(?:-(\d{1,2}))?(?!\d)")


def claude_rejects_sampling(model_name: Optional[str]) -> bool:
    """True for Claude models that reject temperature/top_p/top_k with a 400.

    That is Claude Opus 4.7 and later, every 5.x model, Fable and Mythos.
    Earlier Claude models (3.x, 4.0-4.6) still accept temperature.
    """
    match = _CLAUDE_MODEL_RE.search((model_name or "").lower())
    if not match:
        return False
    family, major, minor = match.group(1), int(match.group(2)), int(match.group(3) or 0)
    if family in ("fable", "mythos") or major >= 5:
        return True
    return major == 4 and minor >= 7


def sampling_kwargs(
    *,
    provider_name: Optional[str],
    model_name: str,
    max_tokens: Optional[int] = None,
    temperature: Optional[float] = 0.0,
    json_mode: bool = False,
    messages: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Token budget, temperature, Ollama context and JSON-mode kwargs only.

    For call sites that assemble model/messages/credentials themselves.
    ``json_mode`` asks for a top-level JSON *object*; don't set it for prompts
    whose answer is a bare array or a single word.
    """
    provider = _provider(provider_name)
    kwargs: Dict[str, Any] = {}
    if is_reasoning_model(model_name):
        # Sampling is fixed on reasoning models; give reasoning room to finish.
        kwargs["max_completion_tokens"] = max(max_tokens or 0, REASONING_MIN_COMPLETION_TOKENS)
        kwargs["reasoning_effort"] = "low"
    elif claude_rejects_sampling(model_name):
        # Thinking is on by default and counts toward max_tokens, and
        # temperature/top_p/top_k return a 400 (drop_params does not strip it).
        kwargs["max_tokens"] = max(max_tokens or 0, REASONING_MIN_COMPLETION_TOKENS)
    else:
        if max_tokens:
            kwargs["max_tokens"] = max_tokens
        if temperature is not None:
            kwargs["temperature"] = temperature

    if provider == "ollama":
        kwargs["num_ctx"] = ollama_num_ctx()

    # OpenAI rejects json_object mode unless a message mentions JSON.
    if json_mode and provider in _JSON_MODE_PROVIDERS and _mentions_json(messages or []):
        kwargs["response_format"] = {"type": "json_object"}
    return kwargs


def build_completion_kwargs(
    *,
    provider_name: Optional[str],
    model_name: str,
    messages: List[Dict[str, Any]],
    api_key: Optional[str] = None,
    api_base: Optional[str] = None,
    max_tokens: Optional[int] = None,
    temperature: Optional[float] = 0.0,
    json_mode: bool = False,
    timeout: Optional[float] = None,
) -> Dict[str, Any]:
    """Build LiteLLM ``completion``/``acompletion`` kwargs for one call."""
    kwargs: Dict[str, Any] = {
        "model": litellm_model_name(provider_name, model_name),
        "messages": messages,
    }
    if api_key:
        kwargs["api_key"] = api_key
    if api_base and _provider(provider_name) not in _NO_API_BASE_PROVIDERS:
        kwargs["api_base"] = api_base
    if timeout:
        kwargs["timeout"] = timeout
    kwargs.update(
        sampling_kwargs(
            provider_name=provider_name,
            model_name=model_name,
            max_tokens=max_tokens,
            temperature=temperature,
            json_mode=json_mode,
            messages=messages,
        )
    )
    return kwargs


def _config_value(config: Any, key: str) -> Any:
    if isinstance(config, dict):
        return config.get(key)
    return getattr(config, key, None)


def build_completion_kwargs_from_config(
    ai_config: Any, messages: List[Dict[str, Any]], **options: Any
) -> Dict[str, Any]:
    """``build_completion_kwargs`` from an AI config (dict or AIConfig-like object)."""
    return build_completion_kwargs(
        provider_name=_config_value(ai_config, "provider_name"),
        model_name=_config_value(ai_config, "model_name") or "",
        api_key=_config_value(ai_config, "api_key"),
        api_base=_config_value(ai_config, "provider_url"),
        messages=messages,
        **options,
    )


def response_text(response: Any) -> str:
    """Extract the first choice's text from a LiteLLM response (object or dict)."""
    try:
        choices = response["choices"] if isinstance(response, dict) else response.choices
        if not choices:
            return ""
        first = choices[0]
        message = first["message"] if isinstance(first, dict) else first.message
        content = message["content"] if isinstance(message, dict) else message.content
        return (content or "").strip()
    except (AttributeError, KeyError, IndexError, TypeError):
        return ""


def _balanced_end(text: str, start: int) -> int:
    """Index just past the brace that closes ``text[start]`` ('{'), or -1.

    Tracks double-quoted strings so braces inside JSON strings don't count.
    """
    depth = 0
    in_string = False
    escaped = False
    for index in range(start, len(text)):
        char = text[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
        elif char == '"':
            in_string = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return index + 1
    return -1


def parse_json_object(text: Optional[str]) -> Optional[Dict[str, Any]]:
    """Return the largest top-level JSON object in ``text``, or None.

    Tolerates code fences and prose around the object. Only top-level brace
    groups are candidates: when one fails to decode (e.g. a reply truncated by
    ``max_tokens``) its nested objects are never returned in its place, since
    a line item is not the document.
    """
    if not text:
        return None
    decoder = json.JSONDecoder()
    best: Optional[Dict[str, Any]] = None
    best_span = -1
    index = text.find("{")
    while index != -1:
        try:
            value, end = decoder.raw_decode(text, index)
        except ValueError:
            end = _balanced_end(text, index)
            if end == -1:
                break  # unbalanced: truncated output, nothing reliable after it
            index = text.find("{", end)
            continue
        if isinstance(value, dict) and end - index > best_span:
            best, best_span = value, end - index
        index = text.find("{", end)
    return best


_TRUE_STRINGS = {"true", "yes", "y", "1"}
_FALSE_STRINGS = {"false", "no", "n", "0"}


def coerce_bool(value: Any) -> Optional[bool]:
    """Strictly interpret a model-provided boolean; ``"false"`` is not True."""
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in _TRUE_STRINGS:
            return True
        if lowered in _FALSE_STRINGS:
            return False
    return None


async def _acompletion(**kwargs: Any) -> Any:
    from litellm import acompletion

    return await acompletion(**kwargs)


async def text_completion(*, db: Any = None, **build_options: Any) -> str:
    """Run one call and return the raw text.

    Pass ``db`` to return the tenant connection to the pool before the
    (slow) model call, as ``commercial.ai.routers.llm.llm_acompletion`` does.
    """
    configure_litellm()
    kwargs = build_completion_kwargs(**build_options)
    if db is not None:
        db.rollback()
    response = await _acompletion(**kwargs)
    return response_text(response)


async def structured_completion(
    *, db: Any = None, json_mode: bool = True, **build_options: Any
) -> Tuple[Optional[Dict[str, Any]], str]:
    """Run one call expecting a JSON object. Returns ``(parsed_or_None, raw_text)``."""
    raw = await text_completion(db=db, json_mode=json_mode, **build_options)
    parsed = parse_json_object(raw)
    if parsed is None:
        logger.warning("LLM response contained no JSON object: %r", raw[:300])
    return parsed, raw


def truncate_middle(text: str, max_chars: int = 12000, tail_chars: int = 4000) -> str:
    """Shorten long text by dropping the middle, keeping the head and the tail."""
    if len(text) <= max_chars:
        return text
    head = text[: max_chars - tail_chars]
    tail = text[-tail_chars:]
    logger.info("Truncated text from %d to ~%d characters (kept head and tail)", len(text), max_chars)
    return f"{head}\n...[middle of document omitted]...\n{tail}"
