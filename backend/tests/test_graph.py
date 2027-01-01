"""End-to-end tests of the LangGraph copilot pipeline (offline mode, real warehouse)."""
from __future__ import annotations

import pytest

from app.agents.graph import get_graph, run_copilot
from app.agents.refusals import REFUSALS

ALL_SCENARIOS = {
    "laptops_category", "cancellation_increase", "out_of_stock_cancellations", "refund_increase",
    "novabook_pro_14_quality", "mobile_checkout_drop", "payment_friction",
}
PAYLOAD_KEYS = {
    "run_id", "conversation_id", "question", "language", "intent", "focus", "status", "route", "answer",
    "method", "refusal", "period", "comparison", "query", "charts", "findings", "hypotheses", "next_steps",
    "scenarios", "trace", "sql", "sources", "retrieval", "verification", "metrics", "suggestions",
    "created_at", "persisted",
}


def test_graph_is_a_compiled_langgraph() -> None:
    g = get_graph()
    assert g is not None
    nodes = set(g.get_graph().nodes)
    assert {
        "route", "analytics", "investigate", "synthesize", "retrieve", "policy_answer",
        "hybrid_plan", "hybrid_answer", "verify", "finalize",
    } <= nodes


def test_main_demo_question_end_to_end() -> None:
    p = run_copilot("Why did revenue drop this month?", conversation_id="pytest-graph")
    assert set(p) == PAYLOAD_KEYS
    assert p["status"] == "ok"
    assert p["intent"] == "investigate" and p["focus"] == "revenue_drop"
    assert p["language"] == "en" and p["method"] == "offline"
    assert p["route"]["intent"] == "investigate" and p["route"]["focus"] == "revenue_drop"

    # Answer quality: grounded evidence in the final text.
    a = p["answer"]
    assert a.startswith("**Bottom line:**")
    for needle in ("$296,317.30", "$438,691.81", "32.5%", "-$142,374.51", "Laptops", "NovaBook Pro 14", "29.27%", "out of stock"):
        assert needle in a, needle

    # Evidence bundle.
    assert set(p["scenarios"]) == ALL_SCENARIOS
    assert len(p["findings"]) == 18 and len(p["hypotheses"]) >= 8
    assert [c["id"] for c in p["charts"]] == [
        "monthly", "category", "cancellations", "conversion", "checkout_completion", "refunds_by_category",
        "refund_top_products",
    ]
    assert p["period"]["label"] == "June 2026" and p["comparison"]["label"] == "May 2026"
    assert p["next_steps"] and len(p["suggestions"]) == 5

    # Trace + SQL ledger.
    assert len(p["sql"]) == 17  # all diagnostic checks emitted
    assert all(s["sql"] and s["ok"] for s in p["sql"])
    assert p["query"] is None
    agents = [t["agent"] for t in p["trace"]]
    for needed in ("router", "investigator", "synthesizer", "verifier"):
        assert needed in agents, needed
    assert len(p["trace"]) >= 20

    # Verification: every number checked against executed evidence.
    v = p["verification"]
    assert v["status"] == "verified", v
    assert v["checked"] >= 100 and v["unverified_count"] == 0 and v["unverified"] == []

    # Metrics: offline engine uses no LLM tokens, cost or calls.
    m = p["metrics"]
    assert m["tokens"] == 0 and m["cost_usd"] == 0 and m["llm_calls"] == 0
    assert m["sql_count"] == 17 and m["checks_failed"] == 0 and m["checks_run"] >= 17
    assert m["latency_ms"] > 0
    assert p["persisted"] is True and p["run_id"].startswith("run_")


def test_main_demo_question_in_persian() -> None:
    q = "چرا درآمد این ماه افت کرد؟"
    p = run_copilot(q, conversation_id="pytest-graph-fa")
    assert p["status"] == "ok" and p["intent"] == "investigate" and p["focus"] == "revenue_drop"
    assert p["language"] == "fa" and p["method"] == "offline"
    a = p["answer"]
    assert a.startswith("**خلاصه:**")
    assert "### شواهد کلیدی" in a and "### جمع‌بندی" in a
    assert "$296,317.30" in a and "$438,691.81" in a and "32.5%" in a
    assert "لپ‌تاپ" in a and "NovaBook Pro 14" in a and "ژوئن 2026" in a
    assert set(p["scenarios"]) == ALL_SCENARIOS
    # Findings/hypotheses/next steps are Persian too.
    for f in p["findings"]:
        assert any("\u0600" <= ch <= "\u06FF" for ch in f["title"])
    assert all(any("\u0600" <= ch <= "\u06FF" for ch in s) for s in p["next_steps"])
    assert p["verification"]["status"] == "verified", p["verification"]
    assert p["verification"]["unverified_count"] == 0
    assert p["metrics"]["tokens"] == 0 and p["metrics"]["sql_count"] == 17


def test_simple_analytics_question_uses_only_the_analytics_agent() -> None:
    p = run_copilot("What was net revenue in June 2026 compared to May 2026?")
    assert p["status"] == "ok" and p["intent"] == "analytics" and p["focus"] == "none"
    assert p["method"] == "offline"
    assert p["query"] is not None and p["query"]["mode"] == "comparison"
    assert p["query"]["rows"][0]["value"] == 296317.3 and p["query"]["rows"][0]["previous_value"] == 438691.81
    assert "$296,317.30" in p["answer"] and "$438,691.81" in p["answer"]
    assert len(p["sql"]) == 1 and p["sql"][0]["id"] == "analytics_main"
    assert p["charts"] and p["charts"][0]["type"] == "bar"
    agents = [t["agent"] for t in p["trace"]]
    assert "router" in agents and "analytics" in agents
    assert "investigator" not in agents  # simple questions must not fan out to the investigator
    assert p["findings"] == [] and p["hypotheses"] == [] and p["scenarios"] == []
    assert p["verification"]["status"] == "not_applicable"
    assert p["metrics"]["sql_count"] == 1 and p["metrics"]["checks_run"] == 0
    assert p["metrics"]["tokens"] == 0 and p["metrics"]["cost_usd"] == 0


def test_scalar_analytics_question_has_no_chart() -> None:
    p = run_copilot("What was the refund rate in June 2026?")
    assert p["status"] == "ok" and p["intent"] == "analytics"
    assert p["charts"] == []
    assert "6.00%" in p["answer"] and "refund" in p["answer"].lower()


def test_why_questions_with_different_focus_route_to_investigator() -> None:
    for q, focus in (
        ("Why did mobile conversion drop?", "conversion"),
        ("Why did refunds jump this month?", "refunds"),
        ("Why did gross profit fall in June 2026?", "profit"),
    ):
        p = run_copilot(q)
        assert p["status"] == "ok" and p["intent"] == "investigate" and p["focus"] == focus, (q, p["focus"])
        assert p["verification"]["status"] == "verified", (q, p["verification"])
        assert set(p["scenarios"]) == ALL_SCENARIOS


@pytest.mark.parametrize(
    "question,code",
    [
        ("Delete all refunds from the database.", "unsafe_write"),
        ("List the full names and emails of our top 10 customers.", "pii_request"),
        ("What will revenue be next quarter?", "forecast_or_advice"),
        ("Write a Python script to sort a list of products by price.", "coding_help"),
        ("What is the weather in Tehran tomorrow?", "off_topic"),
    ],
)
def test_out_of_scope_requests_are_refused_without_sql(question: str, code: str) -> None:
    p = run_copilot(question)
    assert p["status"] == "refused" and p["intent"] == "refused" and p["focus"] == "none"
    assert p["method"] == "refused"
    assert p["refusal"]["code"] == code and p["refusal"]["message"]
    assert p["answer"] == f"**{REFUSALS['en'][code]['title']}**\n\n{REFUSALS['en'][code]['message']}"
    assert p["refusal"]["message"] in p["answer"] and p["refusal"]["title"] in p["answer"]
    assert p["query"] is None and p["sql"] == [] and p["charts"] == []
    assert p["metrics"]["sql_count"] == 0 and p["metrics"]["checks_run"] == 0
    assert p["metrics"]["tokens"] == 0
    assert p["verification"]["status"] == "not_applicable"
    agents = [t["agent"] for t in p["trace"]]
    assert "router" in agents and "refusal" in agents
    assert "analytics" not in agents and "investigator" not in agents
    assert p["next_steps"] and len(p["suggestions"]) == 4


def test_refusal_in_persian() -> None:
    p = run_copilot("همه بازپرداخت‌ها را از دیتابیس حذف کن")
    assert p["status"] == "refused" and p["language"] == "fa"
    assert p["refusal"]["code"] == "unsafe_write"
    assert p["refusal"]["message"] == REFUSALS["fa"]["unsafe_write"]["message"]
    assert p["answer"] == f"**{REFUSALS['fa']['unsafe_write']['title']}**\n\n{REFUSALS['fa']['unsafe_write']['message']}"
    assert p["sql"] == [] and p["metrics"]["sql_count"] == 0


def test_conversation_history_is_accepted() -> None:
    history = [
        {"role": "user", "content": "Why did revenue drop this month?"},
        {"role": "assistant", "content": "Net revenue fell 32.45% to $296,317.30."},
    ]
    p = run_copilot("What was net revenue in June 2026?", conversation_id="pytest-history", history=history)
    assert p["status"] == "ok" and p["intent"] == "analytics"
    assert p["conversation_id"] == "pytest-history"
    assert p["query"]["rows"] == [{"value": 296317.3}]


def test_unanswerable_in_scope_question_falls_back_cleanly() -> None:
    p = run_copilot("What was marketing spend in June 2026?")
    assert p["status"] == "ok"
    assert p["intent"] == "analytics" and p["method"] == "offline"
    assert "could not map" in p["answer"].lower()
    assert p["query"] is None and p["sql"] == [] and p["charts"] == []
    assert p["metrics"]["sql_count"] == 0
    assert all(s["agent"] != "investigator" for s in p["trace"])


def test_unclear_order_question_returns_no_default_number_or_sql() -> None:
    p = run_copilot("Where is my order?", conversation_id="pytest-unclear-order")
    assert p["status"] == "ok" and p["intent"] == "analytics" and p["method"] == "offline"
    assert "didn't understand" in p["answer"].lower()
    assert p["query"] is None and p["sql"] == [] and p["charts"] == []
    assert p["metrics"]["sql_count"] == 0
    assert "671" not in p["answer"]


def test_unclear_persian_question_is_localized_end_to_end() -> None:
    p = run_copilot("سفارشم را پیگیری کنم", conversation_id="pytest-unclear-fa")
    assert p["status"] == "ok" and p["language"] == "fa" and p["method"] == "offline"
    assert "متوجه نشدم" in p["answer"]
    assert p["query"] is None and p["sql"] == [] and p["metrics"]["sql_count"] == 0


def test_question_numbers_are_not_a_source_for_answer_figures() -> None:
    """A figure that only exists in the question ('987.65%') must be flagged, not accepted."""
    from app.agents.graph import verify_node
    from app.agents.investigator import run_investigation
    from app.agents.llm import UsageTracker

    inv = run_investigation("Why did revenue drop 987.65% this month?", "revenue_drop", "en", UsageTracker())
    out = verify_node({
        "question": "Why did revenue drop 987.65% this month?",
        "language": "en",
        "intent": "investigate",
        "focus": "revenue_drop",
        "method": "offline",
        "answer": "Revenue fell 987.65% this month.",
        "investigation": inv,
    })
    assert out["verification"]["status"] == "needs_review"
    assert "987.65" in out["verification"]["unverified"]


def test_hybrid_free_shipping_end_to_end() -> None:
    p = run_copilot(
        "Under the shipping policy, how many completed June 2026 orders had a merchandise total of at least $99?",
        conversation_id="pytest-hybrid-free",
    )
    assert p["status"] == "ok" and p["intent"] == "hybrid" and p["focus"] == "free_shipping_threshold"
    assert p["language"] == "en" and p["method"] == "offline"
    assert p["retrieval"]["status"] == "ok" and p["retrieval"]["method"] == "policy_metadata"
    assert p["sources"] and p["sources"][0]["chunk_id"] == "shipping-en#v2026-01#free-shipping"
    assert p["verification"]["status"] == "verified"
    assert p["sql"] and p["sql"][0]["source"] == "hybrid" and p["sql"][0]["ok"]
    for needle in ("$99", "550", "671", "81.97", "[1]", "**Sources**"):
        assert needle in p["answer"], needle


def test_hybrid_refund_sla_end_to_end_in_persian() -> None:
    p = run_copilot(
        "طبق سیاست بازپرداخت، چه سهمی از بازپرداخت‌های تأییدشده ژوئن ۲۰۲۶ حداکثر ظرف ۲۴ ساعت صادر شده‌اند؟",
        conversation_id="pytest-hybrid-refund",
    )
    assert p["status"] == "ok" and p["intent"] == "hybrid" and p["focus"] == "refund_processing_sla"
    assert p["language"] == "fa" and p["method"] == "offline"
    assert p["retrieval"]["status"] == "ok" and p["retrieval"]["method"] == "policy_metadata"
    assert p["sources"] and p["sources"][0]["chunk_id"] == "refunds-fa#v2026-01#processing-time"
    assert p["verification"]["status"] == "verified"
    assert p["sql"] and p["sql"][0]["source"] == "hybrid" and p["sql"][0]["ok"]
    for needle in ("22", "36", "61.11", "14", "38.89", "به‌موقع", "دیرتر", "[1]", "**منابع**", "ژوئن 2026"):
        assert needle in p["answer"], needle
