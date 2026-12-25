"""Optional LLM access (any OpenAI-compatible chat endpoint) with usage accounting.

When ``LLM_API_KEY`` is not configured the whole Copilot runs on the deterministic
offline engine and this module is never called. Any LLM failure raises ``LLMError``
so the calling agent can fall back to the offline path.
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any

from app.config import settings

logger = logging.getLogger("nexusiq.llm")


class LLMError(RuntimeError):
    """Raised when the optional LLM cannot be reached or returns unusable output."""


@dataclass
class UsageTracker:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    calls: int = 0
    cost_usd: float = 0.0
    models: list[str] = field(default_factory=list)

    def add(self, prompt_tokens: int, completion_tokens: int, model: str) -> None:
        self.prompt_tokens += int(prompt_tokens or 0)
        self.completion_tokens += int(completion_tokens or 0)
        self.calls += 1
        self.cost_usd += (int(prompt_tokens or 0) / 1_000_000) * settings.llm_input_cost_per_million
        self.cost_usd += (int(completion_tokens or 0) / 1_000_000) * settings.llm_output_cost_per_million
        if model not in self.models:
            self.models.append(model)

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens

    def to_dict(self) -> dict[str, Any]:
        return {
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.total_tokens,
            "llm_calls": self.calls,
            "cost_usd": round(self.cost_usd, 6),
            "models": list(self.models),
        }


def parse_json_object(text: str) -> dict[str, Any]:
    """Extract the first JSON object from a model reply (tolerates code fences)."""
    if not text or not text.strip():
        raise LLMError("LLM returned an empty response")
    cleaned = text.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", cleaned, flags=re.DOTALL | re.IGNORECASE)
    if fence:
        cleaned = fence.group(1).strip()
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError:
        try:
            # Models often emit raw newlines / control characters inside JSON strings.
            data = json.loads(cleaned, strict=False)
        except json.JSONDecodeError:
            start, end = cleaned.find("{"), cleaned.rfind("}")
            if start == -1 or end <= start:
                raise LLMError("LLM response did not contain a JSON object") from None
            try:
                data = json.loads(cleaned[start : end + 1], strict=False)
            except json.JSONDecodeError as exc:
                raise LLMError(f"LLM returned invalid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise LLMError("LLM response JSON was not an object")
    return data


def _build_model(max_output_tokens: int):
    try:
        from langchain_openai import ChatOpenAI
    except Exception as exc:  # pragma: no cover - dependency present in requirements
        raise LLMError(f"langchain-openai is not available: {exc}") from exc
    headers: dict[str, str] = {}
    provider = (settings.llm_x_provider or "").strip()
    if provider:
        headers["X-Provider"] = provider
    return ChatOpenAI(
        model=settings.llm_model,
        api_key=settings.llm_api_key,
        base_url=settings.llm_api_root,
        temperature=settings.llm_temperature,
        timeout=settings.llm_timeout_seconds,
        max_retries=1,
        max_tokens=max_output_tokens,
        default_headers=headers or None,
    )


def llm_json(
    system: str,
    user: str,
    usage: UsageTracker,
    *,
    max_output_tokens: int = 1200,
) -> dict[str, Any]:
    """Call the configured chat model and parse a JSON object reply."""
    if not settings.llm_enabled:
        raise LLMError("LLM is not configured (LLM_API_KEY is empty)")
    try:
        from langchain_core.messages import HumanMessage, SystemMessage

        model = _build_model(max_output_tokens)
        response = model.invoke(
            [SystemMessage(content=system), HumanMessage(content=user)],
        )
    except LLMError:
        raise
    except Exception as exc:
        message = f"LLM request failed: {type(exc).__name__}: {str(exc)[:200]}"
        logger.warning(message)
        raise LLMError(message) from exc

    content = getattr(response, "content", "")
    if isinstance(content, list):  # some providers return content blocks
        content = "".join(
            part.get("text", "") if isinstance(part, dict) else str(part) for part in content
        )
    meta = getattr(response, "usage_metadata", None) or {}
    usage.add(int(meta.get("input_tokens") or 0), int(meta.get("output_tokens") or 0), settings.llm_model)
    if isinstance(content, str) and content.strip():
        pass
    try:
        data = parse_json_object(str(content))
    except LLMError as exc:
        logger.warning("LLM returned unusable JSON: %s", str(exc)[:200])
        raise
    return data
