"""Unit tests for the LLM-mode plumbing (no network calls are made)."""
from __future__ import annotations

import pytest

from app.agents import analytics
from app.agents.llm import LLMError, _build_model, parse_json_object
from app.config import Settings, settings


def test_api_root_accepts_full_chat_completions_url() -> None:
    full = Settings(llm_base_url="https://api.nano-gpt.com/api/v1/chat/completions", llm_api_key="k")
    assert full.llm_api_root == "https://api.nano-gpt.com/api/v1"
    root = Settings(llm_base_url="https://api.openai.com/v1/", llm_api_key="k")
    assert root.llm_api_root == "https://api.openai.com/v1"


def test_build_model_sends_x_provider_header(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "llm_api_key", "test-key")
    monkeypatch.setattr(settings, "llm_x_provider", "coralbricks-standard")
    model = _build_model(256)
    assert model.default_headers == {"X-Provider": "coralbricks-standard"}
    assert str(model.openai_api_base).rstrip("/") == settings.llm_api_root


def test_build_model_without_provider_header(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "llm_api_key", "test-key")
    monkeypatch.setattr(settings, "llm_x_provider", None)
    model = _build_model(256)
    assert not model.default_headers


def test_parse_json_object_tolerates_raw_newlines() -> None:
    data = parse_json_object('{"markdown": "line one\nline two", "next_steps": []}')
    assert data["markdown"] == "line one\nline two"


def test_parse_json_object_rejects_garbage() -> None:
    with pytest.raises(LLMError):
        parse_json_object("not json at all")


def test_render_rows_answer_scalar_single_row_and_table() -> None:
    scalar = analytics._render_rows_answer("Net revenue", "currency", ["value"], [{"value": 296317.3}], 296317.3)
    assert scalar == "**Net revenue: $296,317.30**"

    single = analytics._render_rows_answer(
        "June 2026", "currency", ["gross_revenue", "net_revenue"],
        [{"gross_revenue": 315236.07, "net_revenue": 296317.3}], None,
    )
    assert "**Gross revenue:** $315,236.07" in single
    assert "**Net revenue:** $296,317.30" in single

    table = analytics._render_rows_answer(
        "Net revenue by category", "currency", ["label", "value"],
        [{"label": "Laptops", "value": 111560.23}, {"label": "Monitors", "value": 183578.4}], None,
    )
    assert "- **Laptops:** Value: $111,560.23" in table
    assert "- **Monitors:** Value: $183,578.40" in table
