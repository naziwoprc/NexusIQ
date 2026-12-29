"""Tests for the evaluation scorer (normalization and reporting helpers)."""
from __future__ import annotations

from datetime import date, datetime

from evaluation import run_eval
from evaluation.run_eval import (
    _answer_ok_simple,
    _close,
    _fmt,
    _match_rows,
    _match_rows_with_month_labels,
    _month_label_key,
    _normalize_for_match,
)


def test_normalize_persian_and_arabic_digits_percent_and_separators() -> None:
    assert _normalize_for_match("۷۰٫۵٪") == "70.5%"
    assert _normalize_for_match("۴۳۸٬۶۹۱٫۸۱") == "438,691.81"
    assert _normalize_for_match("٤٥٪") == "45%"
    assert _normalize_for_match("$۴۳۸٬۶۹۱٫۸۱") == "$438,691.81"
    assert _normalize_for_match("plain 12.5%") == "plain 12.5%"


def test_simple_answer_accepts_persian_formatted_values() -> None:
    row = [{"value": 438691.81}]
    assert _answer_ok_simple(row, "currency", "Laptops: $438,691.81", {"must_contain": ["Laptops"]})
    assert _answer_ok_simple(row, "currency", "لپ‌تاپ‌ها: $۴۳۸٬۶۹۱٫۸۱", {"must_contain": []})
    assert not _answer_ok_simple(row, "currency", "لپ‌تاپ‌ها: $۴۳۸٬۶۹۱٫۸۲", {"must_contain": []})


def test_simple_answer_accepts_persian_percent_sign_and_digits() -> None:
    assert not _answer_ok_simple([{"value": 70.5}], "percent", "سهم لپ‌تاپ ۷۰٫۵٪ است", {})
    assert _answer_ok_simple([{"value": 70.5}], "percent", "سهم لپ‌تاپ ۷۰٫۵۰٪ است", {})
    assert _answer_ok_simple([{"value": 70.5}], "percent1", "سهم لپ‌تاپ ۷۰٫۵٪ است", {})
    assert not _answer_ok_simple([{"value": 47.4}], "percent1", "تغییر ۴۷٫۳۷٪ است", {})


def test_delta_pct_uses_percent1_and_accepts_persian_forms() -> None:
    row = [{"value": 100.0, "delta_pct": -32.45}]
    assert _answer_ok_simple(row, "number", "۱۰۰ and ۳۲٫۵٪", {})


def test_fmt_outputs_and_tolerances_are_not_loosened() -> None:
    assert _fmt("currency", 438691.81) == "$438,691.81"
    assert _fmt("percent", 70.5) == "70.50%"
    assert _fmt("percent1", -47.4) == "47.4%"
    assert _fmt("number", 36) == "36"

    assert _close(100.0, 100.0)
    assert not _close(100.0, 99.0)
    assert not _close(747.0, 776.0)
    assert _match_rows([{"value": 747.0}], [{"value": 747.0}]) == (True, None)
    ok, mismatch = _match_rows([{"value": 1.0}], [{"a": 1.0}, {"a": 2.0}])
    assert not ok and mismatch["reason"] == "row_count_mismatch"


def test_month_labels_normalize_equivalent_representations() -> None:
    expected = [{"label": "Jul 2025", "value": 327273.38}]
    for actual_label in (
        "Jul 2025", "July 2025", "jul 2025", "2025-07", "2025-07-01",
        "2025-07-01T00:00:00", date(2025, 7, 1), datetime(2025, 7, 15, 12, 30),
    ):
        ok, mismatch = _match_rows_with_month_labels(
            expected, [{"label": actual_label, "value": 327273.38}]
        )
        assert ok and mismatch is None, actual_label
    assert _month_label_key("2025-07") == "Jul 2025"
    assert _month_label_key("July 2025") == "Jul 2025"


def test_month_labels_different_month_or_year_still_fails() -> None:
    expected = [{"label": "Jul 2025", "value": 327273.38}]
    for actual_label in ("Aug 2025", "2025-08", "2025-08-01", "Jul 2024", "2024-07"):
        ok, mismatch = _match_rows_with_month_labels(
            expected, [{"label": actual_label, "value": 327273.38}]
        )
        assert not ok, actual_label
        assert mismatch["reason"] == "row_not_found"
        assert mismatch["expected_row"]["label"] == "Jul 2025"


def test_month_normalization_does_not_touch_non_month_strings_or_numbers() -> None:
    assert _month_label_key("Revenue Jul 2025") is None
    assert _month_label_key("2025-13") is None
    assert _month_label_key("Laptops") is None
    assert not _match_rows_with_month_labels(
        [{"label": "Laptops", "value": 1.0}], [{"label": "Laptop", "value": 1.0}]
    )[0]
    assert not _match_rows_with_month_labels(
        [{"label": "Jul 2025", "value": 1.0}], [{"label": "2025-07", "value": 2.0}]
    )[0]


def test_evaluate_item_uses_month_label_normalization(monkeypatch) -> None:
    item = {
        "id": "S12", "category": "simple", "question": "Show monthly net revenue over the last 12 months",
        "ref_sql": "ignored", "unit": "currency", "must_contain": [],
    }
    answer = "Jul 2025: $327,273.38"
    payload = {
        "intent": "analytics", "focus": "none", "answer": answer,
        "query": {"rows": [{"label": "2025-07", "value": 327273.38}]},
        "metrics": {"tokens": 1, "cost_usd": 0.0, "sql_count": 1},
    }
    monkeypatch.setattr(run_eval, "_ref_rows", lambda sql: [{"label": "Jul 2025", "value": 327273.38}])
    monkeypatch.setattr(run_eval, "run_copilot", lambda *a, **k: payload)

    result = run_eval.evaluate_item(item)
    assert result["sql_ok"] is True and result["answer_ok"] is True

    payload["query"]["rows"] = [{"label": "2025-08", "value": 327273.38}]
    result = run_eval.evaluate_item(item)
    assert result["sql_ok"] is False


def _eval_item(qid: str, category: str, method: str, **overrides):
    item = {
        "id": qid, "category": category, "question": "q", "path_ok": True,
        "sql_ok": None if category == "out_of_scope" else True,
        "answer_ok": True, "latency_ms": 1.0, "tokens": 0, "cost_usd": 0.0,
        "method": method, "llm_fallback": False,
    }
    item.update(overrides)
    return item


def _eval_meta(llm_enabled: bool = True) -> dict:
    return {
        "generated_at": "2026-01-01T00:00:00+00:00", "mode": "llm" if llm_enabled else "offline",
        "llm_enabled": llm_enabled,
        "dataset": {"seed": 1, "window": "2024-07-01..2026-06-30", "current_month": "2026-06", "previous_month": "2026-05"},
    }


def test_summary_counts_fallbacks_and_report_shows_them() -> None:
    items = [
        _eval_item("S1", "simple", "llm"),
        _eval_item("S2", "simple", "offline"),
        _eval_item("A1", "analytical", "offline_fallback", llm_fallback=True,
                   expected_scenarios=["x"], returned_scenarios=["x"], scenario_recall_ok=True),
        _eval_item("A2", "analytical", "llm", llm_fallback=True,
                   expected_scenarios=["x"], returned_scenarios=["x"], scenario_recall_ok=True),
        _eval_item("O1", "out_of_scope", "refused"),
    ]
    summary = run_eval.summarize(items, _eval_meta(llm_enabled=True))
    overall = summary["overall"]
    assert overall["fallback_count"] == 3
    assert overall["fallback_items"] == ["S2", "A1", "A2"]
    assert overall["method_counts"] == {"llm": 2, "offline": 1, "offline_fallback": 1, "refused": 1}
    assert summary["by_category"]["simple"]["fallback_count"] == 1
    assert summary["by_category"]["analytical"]["fallback_count"] == 2
    report = run_eval.render_report(summary)
    assert "| Fallback answers (offline when LLM enabled) | **3** (S2, A1, A2) |" in report


def test_summary_does_not_count_offline_mode_answers_as_fallbacks() -> None:
    summary = run_eval.summarize([_eval_item("S1", "simple", "offline")], _eval_meta(llm_enabled=False))
    assert summary["overall"]["fallback_count"] == 0
