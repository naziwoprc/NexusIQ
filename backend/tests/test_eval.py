"""Tests for the evaluation scorer (item 1: Persian digit/percent normalization)."""
from __future__ import annotations

from evaluation.run_eval import (
    _answer_ok_simple,
    _close,
    _fmt,
    _match_rows,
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
