from abc import ABC, abstractmethod
from typing import Any, Dict, List, Optional, Union
from sqlalchemy.orm import Session
from dataclasses import dataclass


_RISK_LEVELS = ("low", "medium", "high", "critical")


def normalize_audit_result(result: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Make an LLM audit verdict safe to branch on.

    The string "false" is truthy, so `if result.get("is_phantom")` fired an
    alert on an explicit "no". Flags become real booleans, risk_score is
    clamped to 0-100, and an unknown risk_level is derived from the score.
    """
    if not isinstance(result, dict):
        return None
    from core.utils.llm_structured import coerce_bool

    cleaned = dict(result)
    for key, value in result.items():
        if key.startswith("is_"):
            cleaned[key] = coerce_bool(value) is True
    try:
        score = float(result.get("risk_score"))
        cleaned["risk_score"] = max(0.0, min(100.0, score))
    except (TypeError, ValueError):
        cleaned.pop("risk_score", None)
    level = str(result.get("risk_level") or "").strip().lower()
    if level not in _RISK_LEVELS:
        score = cleaned.get("risk_score")
        if score is None:
            cleaned.pop("risk_level", None)
        else:
            cleaned["risk_level"] = "high" if score >= 70 else "medium" if score >= 40 else "low"
    else:
        cleaned["risk_level"] = level
    return cleaned


@dataclass
class AnomalyResult:
    """Result of a single anomaly detection rule."""

    risk_score: float  # 0.0 to 100.0
    risk_level: str  # low, medium, high, critical
    reason: str
    rule_id: str
    details: Optional[Dict[str, Any]] = None


class BaseAnomalyRule(ABC):
    """
    Abstract base class for all anomaly detection rules.
    """

    @property
    @abstractmethod
    def rule_id(self) -> str:
        """Unique identifier for the rule."""
        pass

    @property
    @abstractmethod
    def name(self) -> str:
        """Human-readable name of the rule."""
        pass

    @property
    @abstractmethod
    def description(self) -> str:
        """Detailed description of what the rule detects."""
        pass

    @abstractmethod
    async def analyze(
        self,
        db: Session,
        entity: Any,
        entity_type: str,
        context: Optional[Dict[str, Any]] = None,
    ) -> Optional[AnomalyResult]:
        """
        Analyze an entity for anomalies.
        """
        pass

    async def _run_ai_audit(
        self,
        db: Session,
        prompt_name: str,
        variables: Dict[str, Any],
        ai_config: Optional[Dict[str, Any]] = None,
        attachment_paths: Optional[List[str]] = None,
    ) -> Optional[Dict[str, Any]]:
        """Helper to run AI forensic analysis using the prompt service and LiteLLM."""
        if not ai_config:
            return None

        from commercial.prompt_management.services.prompt_service import PromptService
        from litellm import acompletion as completion
        import logging
        import base64
        import os

        logger = logging.getLogger(__name__)

        try:
            # 1. Get the formatted prompt
            prompt_service = PromptService(db)
            prompt = prompt_service.get_prompt(prompt_name, variables)

            # 2. Prepare LiteLLM configuration
            provider = ai_config.get("provider_name", "ollama")
            model = ai_config.get("model_name", "llama3.2-vision:11b")
            api_key = ai_config.get("api_key")
            api_base = ai_config.get("provider_url")

            logger.info(
                f"AI Audit using provider={provider}, model={model}, api_base={api_base}"
            )

            # Format model for LiteLLM
            litellm_model = f"{provider}/{model}" if "/" not in model else model

            # 3. Construct messages (multimodal if attachments present)
            content = [{"type": "text", "text": prompt}]

            if attachment_paths:
                for path in attachment_paths:
                    if not os.path.exists(path):
                        continue

                    with open(path, "rb") as image_file:
                        encoded_string = base64.b64encode(image_file.read()).decode(
                            "utf-8"
                        )
                        mime_type = "image/jpeg"  # Default
                        if path.lower().endswith(".png"):
                            mime_type = "image/png"
                        elif path.lower().endswith(".webp"):
                            mime_type = "image/webp"

                        content.append(
                            {
                                "type": "image_url",
                                "image_url": {
                                    "url": f"data:{mime_type};base64,{encoded_string}"
                                },
                            }
                        )

            kwargs = {
                "model": litellm_model,
                "messages": [
                    {"role": "user", "content": content if attachment_paths else prompt}
                ],
                "response_format": {"type": "json_object"},
            }
            if api_key:
                kwargs["api_key"] = api_key
            if api_base and provider != "openai":
                kwargs["api_base"] = api_base
            # Deterministic scoring (no temperature was set, so results varied
            # run to run) plus num_ctx for Ollama and reasoning-model budgets.
            from core.utils.llm_structured import parse_json_object, sampling_kwargs

            kwargs.update(sampling_kwargs(provider_name=provider, model_name=model, temperature=0.0))

            # 4. Call LLM
            response = await completion(**kwargs)
            content_resp = response.choices[0].message.content

            # 5. Parse result
            if isinstance(content_resp, str):
                return normalize_audit_result(parse_json_object(content_resp))
            return None

        except Exception as e:
            logger.error(f"AI Audit failed for {prompt_name}: {e}")
            return None
