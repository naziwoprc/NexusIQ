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


def test_render_rows_answer_persian() -> None:
    """Persian questions get Persian wrapper text, Persian digits for counts and Persian column labels."""
    scalar = analytics._render_rows_answer("درآمد خالص", "currency", ["value"], [{"value": 296317.3}], 296317.3, "fa")
    assert scalar == "**درآمد خالص: $296,317.30**"

    single = analytics._render_rows_answer(
        "ژوئن 2026", "currency", ["gross_revenue", "net_revenue"],
        [{"gross_revenue": 315236.07, "net_revenue": 296317.3}], None, "fa",
    )
    assert "**درآمد ناخالص:** $315,236.07" in single
    assert "**درآمد خالص:** $296,317.30" in single

    table = analytics._render_rows_answer(
        "درآمد خالص به تفکیک دسته", "currency", ["label", "value"],
        [{"label": "Laptops", "value": 111560.23}, {"label": "Monitors", "value": 183578.4}], None, "fa",
    )
    assert table.startswith("**درآمد خالص به تفکیک دسته** — ۲ ردیف برگشت:")
    assert "- **Laptops:** مقدار: $111,560.23" in table
    assert "- **Monitors:** مقدار: $183,578.40" in table

    many = analytics._render_rows_answer(
        "x", "number", ["label", "value"], [{"label": f"r{i}", "value": i} for i in range(10)], None, "fa",
    )
    assert "…و ۲ ردیف دیگر (جدول را ببین)." in many

    empty = analytics._render_rows_answer("x", "number", ["value"], [], None, "fa")
    assert "ردیفی برنگشت." in empty
    assert analytics._humanize_column("unknown_col", "fa") == "unknown col"
    assert analytics._humanize_column("unknown_col", "en") == "Unknown col"


def test_sql_prompt_requires_single_row_for_superlatives() -> None:
    from app.agents.prompts import SQL_SYSTEM

    assert "exactly ONE row" in SQL_SYSTEM
    assert "LIMIT 1" in SQL_SYSTEM


def test_sql_prompt_requires_one_row_comparison_contract() -> None:
    from app.agents.prompts import SQL_SYSTEM

    for token in ("previous_value", "change_value", "delta_pct", "CROSS JOIN", "one row per group"):
        assert token in SQL_SYSTEM


def test_comparison_detection_bilingual_and_grouped() -> None:
    from app.agents import offline_sql

    assert offline_sql.is_comparison_question("What was net revenue in May 2026 compared to April 2026?")
    assert offline_sql.is_comparison_question("درآمد خالص ژوئن ۲۰۲۶ در مقایسه با مه ۲۰۲۶ چقدر بود؟")
    assert not offline_sql.is_grouped_comparison_question("What was net revenue in May 2026 compared to April 2026?")
    assert offline_sql.is_grouped_comparison_question("Compare net revenue by category in June vs May 2026")


def test_sql_prompt_uses_shared_metric_definitions_including_active_customers() -> None:
    from app.agents.prompts import SEMANTIC_DOC, SQL_SYSTEM
    from app.services.kpi import METRIC_DEFINITIONS

    assert "active customers" in METRIC_DEFINITIONS
    assert "COUNT(DISTINCT orders.customer_id)" in METRIC_DEFINITIONS["active customers"]
    assert "active customers" in SEMANTIC_DOC
    assert METRIC_DEFINITIONS["active customers"] in SQL_SYSTEM
    for name, definition in METRIC_DEFINITIONS.items():
        assert f"- {name} = {definition}" in SEMANTIC_DOC


@pytest.mark.parametrize(
    "question",
    [
        "Which category generated the most revenue in June 2026?",
        "Which product had the highest net revenue in June 2026?",
    ],
)
def test_llm_single_top_question_retries_multi_row_ranking(
    monkeypatch: pytest.MonkeyPatch, question: str
) -> None:
    """S5/S7-style superlatives must return one row; a full ranking is rejected and retried."""
    from types import SimpleNamespace

    from app.agents.llm import UsageTracker

    multi_sql = "SELECT label, value FROM t ORDER BY value DESC"
    single_sql = "SELECT label, value FROM t ORDER BY value DESC LIMIT 1"
    replies = [
        {"sql": multi_sql, "title": "Ranking", "unit": "currency", "chart_type": "bar"},
        {"sql": single_sql, "title": "Top", "unit": "currency", "chart_type": "bar"},
    ]
    rows_by_sql = {
        multi_sql: [{"label": "Laptops", "value": 111560.23}, {"label": "Monitors", "value": 183578.4}],
        single_sql: [{"label": "Laptops", "value": 111560.23}],
    }
    seen_users: list[str] = []

    def fake_llm_json(system: str, user: str, usage, max_output_tokens: int = 0):
        seen_users.append(user)
        return replies.pop(0)

    def fake_execute(sql: str):
        rows = rows_by_sql[sql]
        return SimpleNamespace(
            columns=["label", "value"], rows=rows, row_count=len(rows), truncated=False,
            duration_ms=1.0, guard={"tables": []},
        )

    monkeypatch.setattr(analytics, "llm_json", fake_llm_json)
    monkeypatch.setattr(analytics, "validate_sql", lambda sql: None)
    monkeypatch.setattr(analytics, "execute_sql", fake_execute)

    out = analytics._run_llm(question, UsageTracker())
    assert out is not None
    assert out["sql"] == single_sql
    assert out["rows"] == [{"label": "Laptops", "value": 111560.23}]
    assert len(seen_users) == 2
    assert "previous SQL failed" in seen_users[1]
    assert "returned 2 rows" in seen_users[1]
    assert "exactly ONE row" in seen_users[1]


def test_llm_comparison_retries_time_series_to_one_wide_row(monkeypatch: pytest.MonkeyPatch) -> None:
    """Comparison questions must return one row with value/previous/change/percent, not two period rows."""
    from types import SimpleNamespace

    from app.agents.llm import UsageTracker

    long_sql = "SELECT label, value FROM t ORDER BY label"
    wide_sql = "WITH cur AS (SELECT 1 AS value), prev AS (SELECT 2 AS value) SELECT cur.value AS value, prev.value AS previous_value, -1 AS change_value, -50.0 AS delta_pct FROM cur CROSS JOIN prev"
    replies = [
        {"sql": long_sql, "title": "Net revenue — Jun vs May", "unit": "currency", "chart_type": "line"},
        {"sql": wide_sql, "title": "Net revenue — Jun vs May", "unit": "currency", "chart_type": "comparison"},
    ]
    rows_by_sql = {
        long_sql: [{"label": "2026-05", "value": 438691.81}, {"label": "2026-06", "value": 296317.3}],
        wide_sql: [{
            "value": 296317.3, "previous_value": 438691.81,
            "change_value": -142374.51, "delta_pct": -32.45,
        }],
    }
    cols_by_sql = {
        long_sql: ["label", "value"],
        wide_sql: ["value", "previous_value", "change_value", "delta_pct"],
    }
    seen_users: list[str] = []

    def fake_llm_json(system: str, user: str, usage, max_output_tokens: int = 0):
        seen_users.append(user)
        return replies.pop(0)

    def fake_execute(sql: str):
        rows = rows_by_sql[sql]
        return SimpleNamespace(
            columns=cols_by_sql[sql], rows=rows, row_count=len(rows), truncated=False,
            duration_ms=1.0, guard={"tables": []},
        )

    monkeypatch.setattr(analytics, "llm_json", fake_llm_json)
    monkeypatch.setattr(analytics, "validate_sql", lambda sql: None)
    monkeypatch.setattr(analytics, "execute_sql", fake_execute)

    out = analytics._run_llm("What was net revenue in June 2026 compared to May 2026?", UsageTracker())
    assert out is not None
    assert out["sql"] == wide_sql
    assert out["rows"] == rows_by_sql[wide_sql]
    assert len(seen_users) == 2
    assert "previous_value" in seen_users[1] and "returned 2 rows" in seen_users[1]
    assert "$296,317.30" in out["answer"] and "$438,691.81" in out["answer"]
    assert "-$142,374.51" in out["answer"] and "32.5%" in out["answer"]


def test_llm_comparison_wrong_shape_is_rejected_after_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    from app.agents.llm import UsageTracker

    long_sql = "SELECT label, value FROM t ORDER BY label"
    replies = [
        {"sql": long_sql, "title": "Net revenue", "unit": "currency", "chart_type": "line"},
        {"sql": long_sql, "title": "Net revenue", "unit": "currency", "chart_type": "line"},
    ]

    def fake_llm_json(system: str, user: str, usage, max_output_tokens: int = 0):
        return replies.pop(0)

    def fake_execute(sql: str):
        rows = [{"label": "2026-05", "value": 438691.81}, {"label": "2026-06", "value": 296317.3}]
        return SimpleNamespace(
            columns=["label", "value"], rows=rows, row_count=2, truncated=False,
            duration_ms=1.0, guard={"tables": []},
        )

    monkeypatch.setattr(analytics, "llm_json", fake_llm_json)
    monkeypatch.setattr(analytics, "validate_sql", lambda sql: None)
    monkeypatch.setattr(analytics, "execute_sql", fake_execute)

    assert analytics._run_llm("What was net revenue in June 2026 compared to May 2026?", UsageTracker()) is None


def test_llm_analytics_renders_answer_in_the_question_language(monkeypatch: pytest.MonkeyPatch) -> None:
    """`_run_llm` passes the detected language to the prompt and to the row renderer."""
    from types import SimpleNamespace

    from app.agents.llm import UsageTracker

    seen: dict[str, str] = {}

    def fake_llm_json(system, user, usage, max_output_tokens=0):
        seen["user"] = user
        return {"sql": "SELECT 1 AS value", "title": "درآمد خالص", "unit": "currency", "chart_type": "value"}

    qr = SimpleNamespace(
        columns=["value"], rows=[{"value": 296317.3}], row_count=1, truncated=False, duration_ms=1.0, guard={"tables": []}
    )
    monkeypatch.setattr(analytics, "llm_json", fake_llm_json)
    monkeypatch.setattr(analytics, "validate_sql", lambda sql: None)
    monkeypatch.setattr(analytics, "execute_sql", lambda sql: qr)

    out_fa = analytics._run_llm("درآمد خالص ژوئن 2026 چقدر بود؟", UsageTracker())
    assert out_fa is not None
    assert out_fa["answer"] == "**درآمد خالص: $296,317.30**"
    assert "Answer language: Persian (Farsi)" in seen["user"]

    out_en = analytics._run_llm("What was net revenue in June 2026?", UsageTracker())
    assert out_en is not None
    assert "Answer language: English" in seen["user"]
