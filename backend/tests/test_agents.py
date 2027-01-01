"""Tests for the analytics agent, investigator and synthesizer (executed against the seeded warehouse)."""
from __future__ import annotations

import pytest

from app.agents import analytics
from app.agents.investigator import InvestigationError, run_investigation
from app.agents.synthesizer import bottom_line, offline_answer, synthesize
from app.db import readonly_engine

ALL_SCENARIOS = {
    "laptops_category", "cancellation_increase", "out_of_stock_cancellations", "refund_increase",
    "novabook_pro_14_quality", "mobile_checkout_drop", "payment_friction",
}


# --------------------------------------------------------------------------- analytics
def test_net_revenue_value_june_2026() -> None:
    out = analytics.run_analytics("What was net revenue in June 2026?")
    assert out["mode"] == "value" and out["metric"] == "net_revenue"
    assert out["rows"] == [{"value": 296317.3}]
    assert "$296,317.30" in out["answer"]
    assert out["method"] == "offline" and out["sql"].lstrip().upper().startswith("SELECT")
    assert "orders" in out["guard"]["tables"]


def test_net_revenue_comparison_june_vs_may_2026() -> None:
    out = analytics.run_analytics("What was net revenue in June 2026 compared to May 2026?")
    assert out["mode"] == "comparison"
    row = out["rows"][0]
    assert row["value"] == 296317.3 and row["previous_value"] == 438691.81
    assert row["change_value"] == pytest.approx(-142374.51, abs=0.011)
    assert row["delta_pct"] == pytest.approx(-32.45, abs=0.011)
    assert "$296,317.30" in out["answer"] and "$438,691.81" in out["answer"]
    assert "32.5%" in out["answer"] and "-$142,374.51" in out["answer"]
    assert out["chart"]["type"] == "bar" and out["chart"]["unit"] == "currency"
    assert {d["label"] for d in out["chart"]["data"]} == {"June 2026", "May 2026"}


def test_gross_profit_q2_2026() -> None:
    out = analytics.run_analytics("What was gross profit in Q2 2026?")
    assert out["metric"] == "gross_profit"
    # Expected value is computed from the warehouse itself (no hardcoded dataset constants).
    with readonly_engine.connect() as conn:
        months = conn.exec_driver_sql(
            "WITH m AS (SELECT date_trunc('month', o.order_date) AS mo, SUM(oi.line_total) AS g, "
            "SUM(oi.quantity * oi.unit_cost) AS c FROM orders o JOIN order_items oi ON oi.order_id = o.order_id "
            "WHERE o.status = 'completed' AND o.order_date >= '2026-04-01' AND o.order_date < '2026-07-01' GROUP BY 1), "
            "r AS (SELECT date_trunc('month', refunded_at) AS mo, SUM(amount) AS rv FROM refunds WHERE status = 'approved' "
            "AND refunded_at >= '2026-04-01' AND refunded_at < '2026-07-01' GROUP BY 1) "
            "SELECT ROUND(SUM(g - c - COALESCE(rv, 0)), 2) FROM m LEFT JOIN r ON r.mo = m.mo"
        ).scalar_one()
    expected = float(months)
    assert expected > 0
    assert out["rows"][0]["value"] == pytest.approx(expected, abs=0.011)
    assert out["period"]["label"] == "Q2 2026"


def test_completed_orders_and_active_customers() -> None:
    orders = analytics.run_analytics("How many completed orders were there in June 2026?")
    assert orders["rows"][0]["value"] == 671
    customers = analytics.run_analytics("How many active customers were there in June 2026?")
    with readonly_engine.connect() as conn:
        expected = conn.exec_driver_sql(
            "SELECT COUNT(DISTINCT customer_id) FROM orders WHERE status = 'completed' "
            "AND order_date >= '2026-06-01' AND order_date < '2026-07-01'"
        ).scalar_one()
    assert customers["rows"][0]["value"] == int(expected)


def test_ranking_and_grouped_answers() -> None:
    top_cat = analytics.run_analytics("Which category generated the most revenue in June 2026?")
    assert top_cat["mode"] == "ranking" and top_cat["group"] == "category"
    assert top_cat["rows"][0]["label"] == "Laptops"
    assert top_cat["rows"][0]["value"] == pytest.approx(111560.23, abs=0.011)
    assert "Laptops" in top_cat["answer"]

    by_cat = analytics.run_analytics("What was net revenue by category in June 2026?")
    assert by_cat["mode"] == "grouped" and len(by_cat["rows"]) == 6
    assert sum(r["value"] for r in by_cat["rows"]) == pytest.approx(296317.3, abs=0.05)
    assert by_cat["chart"]["type"] == "bar"

    top_product = analytics.run_analytics("Which product had the highest net revenue in June 2026?")
    assert top_product["rows"][0]["label"] == "Vantage 27 4K Monitor"


def test_rates_and_aov() -> None:
    refund_rate = analytics.run_analytics("What was the refund rate in June 2026?")
    assert refund_rate["rows"][0]["value"] == pytest.approx(6.0, abs=0.011)
    cancel_rate = analytics.run_analytics("What was the cancellation rate in June 2026?")
    assert cancel_rate["rows"][0]["value"] == pytest.approx(9.45, abs=0.011)
    aov = analytics.run_analytics("What was the average order value in May 2026?")
    assert aov["rows"][0]["value"] == pytest.approx(529.74, abs=0.011)


def test_monthly_trend_rows_are_human_readable_and_ordered() -> None:
    out = analytics.run_analytics("Show monthly net revenue over the last 12 months")
    assert out["mode"] == "grouped" and out["group"] == "month"
    assert len(out["rows"]) == 12
    labels = [r["label"] for r in out["rows"]]
    assert labels[0] == "Jul 2025" and labels[-1] == "Jun 2026"
    assert out["rows"][0]["value"] == pytest.approx(327273.38, abs=0.011)
    assert out["rows"][-1]["value"] == pytest.approx(296317.30, abs=0.011)
    assert out["chart"]["type"] == "line"
    assert out["chart"]["data"][0]["label"] == "Jul 2025"
    assert out["chart"]["data"][-1]["label"] == "Jun 2026"
    assert len(out["chart"]["data"]) == 12
    assert out["chart"]["data"][-1]["value"] == pytest.approx(296317.30, abs=0.011)
    # The markdown answer shows the first 8 months and points to the table for the rest.
    assert "Jul 2025" in out["answer"] and "$327,273.38" in out["answer"]
    assert "Feb 2026" in out["answer"] and "more rows" in out["answer"]


def test_unmapped_question_returns_safe_no_match_answer() -> None:
    out = analytics.run_analytics("What was the meaning of life?")
    assert out["mode"] == "unmatched" and out["rows"] == [] and out["sql"] == ""
    assert "could not map" in out["answer"].lower()
    assert "didn't understand" in out["answer"].lower()
    assert out["chart"] is None


@pytest.mark.parametrize(
    "question",
    [
        "Where is my order?",
        "Can you change the color of my order?",
        "Please cancel my order and tell me what happens next.",
        "I want a refund for my last order.",
        "My customers keep asking about this.",
        "I opened a support ticket yesterday.",
        "Why is the sky blue?",
        "Why is my invoice wrong?",
    ],
)
def test_unclear_question_with_generic_noun_returns_no_sql_or_default_number(question: str) -> None:
    out = analytics.run_analytics(question)
    assert out["mode"] == "unmatched" and out["rows"] == [] and out["sql"] == ""
    assert out["row_count"] == 0 and out["chart"] is None
    assert out["period"] is not None  # response metadata only; no figure is produced
    assert "could not map" in out["answer"].lower()


def test_unclear_persian_question_returns_localized_message_without_sql() -> None:
    out = analytics.run_analytics("می‌خواهم سفارشم را پیگیری کنم")
    assert out["mode"] == "unmatched" and out["rows"] == [] and out["sql"] == ""
    assert "متوجه نشدم" in out["answer"]
    assert "could not map" not in out["answer"].lower()


@pytest.mark.parametrize(
    "question,metric",
    [
        ("Total refunds in June 2026", "refunds_total"),
        ("How many support tickets were created in June 2026?", "tickets_count"),
        ("How many units were sold in June 2026?", "units_sold"),
        ("How many sessions were there in June 2026?", "sessions_count"),
        ("Orders by month in 2026", "orders_count"),
        ("Customers by region in June 2026", "customers_count"),
    ],
)
def test_generic_metric_nouns_still_map_with_a_clear_analytics_cue(question: str, metric: str) -> None:
    from app.agents import offline_sql as off
    from app.agents.timeparse import latest_month

    spec = off.build_query_spec(question, default_period=latest_month())
    assert spec is not None and spec.metric == metric


# --------------------------------------------------------------------------- investigator
def test_main_investigation_findings_scenarios_and_hypotheses() -> None:
    inv = run_investigation("Why did revenue drop this month?", "revenue_drop", "en")
    assert inv["focus"] == "revenue_drop" and inv["language"] == "en"
    assert inv["period"]["label"] == "June 2026" and inv["previous"]["label"] == "May 2026"

    # The full check battery runs and every check succeeds.
    checks = inv["checks"]
    assert len(checks) == 17
    assert all(c["ok"] for c in checks), [(c["id"], c.get("error")) for c in checks if not c["ok"]]
    assert all("sql" in c and c["sql"] for c in checks)
    assert set(inv["check_results"]) >= {"headline", "category", "cancellations", "refunds_by_category", "payment_failures"}

    # Facts.
    F = inv["facts"]
    h = F["headline"]
    assert h["net_cur"] == 296317.3 and h["net_prev"] == 438691.81
    assert h["net_pct"] == pytest.approx(-32.45, abs=0.011)
    assert h["net_change"] == pytest.approx(-142374.51, abs=0.011)
    assert h["gp_cur"] == 85042.3 and h["gp_prev"] == 141451.81
    assert h["ref_change"] == pytest.approx(14750.71, abs=0.011)
    assert F["laptops"]["share_of_change"] == pytest.approx(70.5, abs=0.11)
    assert F["laptops"]["cur_net"] == 111560.23 and F["laptops"]["prev_net"] == 211984.16
    assert F["refunds"]["quality"]["share_of_amount"] == pytest.approx(94.1, abs=0.11)
    assert F["refunds"]["top_product"]["name"] == "NovaBook Pro 14"
    assert F["refunds"]["top_product"]["amount"] == 5414.72
    assert F["cancellations"]["laptop"]["rate_cur"] == 29.27
    assert F["cancellations"]["laptop"]["rate_prev"] == 7.23
    assert F["devices"]["mobile"]["cur"]["conversion_rate"] == 1.45
    assert F["payments"]["rate_cur"] == pytest.approx(4.05, abs=0.011)

    # All seven planted scenarios are recognised.
    assert set(inv["scenarios"]) == ALL_SCENARIOS

    # Findings: ordered by focus, all required topics present.
    ids = [f["id"] for f in inv["findings"]]
    assert ids[:3] == ["headline", "category", "products"]
    for needed in ("cancellation", "cancel_reasons", "refund", "refund_product", "refund_reason",
                   "refund_product_reason", "conversion", "payment", "tickets", "profit", "mix_aov", "headline"):
        assert needed in ids, needed
    assert len(set(ids)) == len(ids)
    for f in inv["findings"]:
        assert f["title"] and f["detail"]

    # Hypotheses: the five stories are supported, two partially, three rejected.
    by_id = {h_["key"]: h_ for h_ in inv["hypotheses"]}
    for hid in ("laptop_category_collapse", "laptop_cancellations_out_of_stock", "laptop_refunds_quality",
                "novabook_pro_14_quality", "mobile_checkout_leak"):
        assert by_id[hid]["status"] == "supported", hid
    assert by_id["payment_failure_amplifier"]["status"] == "partially_supported"
    assert by_id["aov_pricing"]["status"] == "partially_supported"
    for hid in ("traffic_decline", "seasonality", "regional_or_segment_shock"):
        assert by_id[hid]["status"] == "not_supported", hid

    # Charts.
    chart_ids = [c["id"] for c in inv["charts"]]
    assert chart_ids == ["monthly", "category", "cancellations", "conversion", "checkout_completion",
                         "refunds_by_category", "refund_top_products"]
    assert inv["charts_by_id"]["monthly"]["type"] == "line" and len(inv["charts_by_id"]["monthly"]["data"]) == 12
    assert inv["charts_by_id"]["category"]["type"] == "comparison"
    for c in inv["charts"]:
        assert c["x_key"] == "label" and c["data"] and c["series"] and c["unit"] in ("currency", "percent", "number")


def test_investigation_is_bilingual() -> None:
    inv_en = run_investigation("Why did revenue drop this month?", "revenue_drop", "en")
    inv_fa = run_investigation("چرا درآمد این ماه افت کرد؟", "revenue_drop", "fa")
    assert set(inv_en["scenarios"]) == set(inv_fa["scenarios"]) == ALL_SCENARIOS
    for f in inv_fa["findings"]:
        assert any("\u0600" <= ch <= "\u06FF" for ch in f["title"]), f["id"]
    assert all(any("\u0600" <= ch <= "\u06FF" for ch in h_["label"]) for h_ in inv_fa["hypotheses"])
    # Same underlying numbers in both languages.
    assert inv_fa["facts"]["headline"]["net_cur"] == inv_en["facts"]["headline"]["net_cur"]
    assert inv_fa["facts"]["laptops"]["share_of_change"] == inv_en["facts"]["laptops"]["share_of_change"]
    assert "ژوئن 2026" in next(f["title"] for f in inv_fa["findings"] if f["id"] == "headline")


@pytest.mark.parametrize(
    "focus,question,expect_scenario",
    [
        ("refunds", "Why did refunds jump this month?", "refund_increase"),
        ("product_refunds", "Why did NovaBook Pro 14 refunds increase?", "novabook_pro_14_quality"),
        ("cancellations", "Why did cancellations increase in June 2026?", "out_of_stock_cancellations"),
        ("conversion", "Why did mobile conversion drop?", "mobile_checkout_drop"),
        ("profit", "Why did gross profit fall in June 2026?", "laptops_category"),
        ("traffic", "Why did traffic fall this month?", "mobile_checkout_drop"),
        ("category", "Why did Laptops revenue decline in June 2026?", "laptops_category"),
    ],
)
def test_focus_specific_investigations(focus: str, question: str, expect_scenario: str) -> None:
    inv = run_investigation(question, focus, "en")
    assert inv["focus"] == focus
    assert expect_scenario in inv["scenarios"]
    assert set(inv["scenarios"]).issubset(ALL_SCENARIOS) and len(inv["scenarios"]) == 7
    assert len(inv["checks"]) == 17 and all(c["ok"] for c in inv["checks"])
    # Focus ordering puts the relevant finding at the top.
    lead = {
        "refunds": {"refund"}, "product_refunds": {"refund_product", "refund_product_reason"},
        "cancellations": {"cancellation"}, "conversion": {"conversion", "checkout_completion"},
        "profit": {"profit"}, "traffic": {"traffic"}, "category": {"category"},
    }
    assert inv["findings"][0]["id"] in lead[focus], (focus, [f["id"] for f in inv["findings"]][:3])


def test_unknown_focus_falls_back_to_revenue_drop() -> None:
    inv = run_investigation("Why did revenue drop?", "not-a-focus", "en")
    assert inv["focus"] == "revenue_drop"


# --------------------------------------------------------------------------- synthesizer (offline)
def test_offline_answer_contains_sections_and_grounded_numbers() -> None:
    inv = run_investigation("Why did revenue drop this month?", "revenue_drop", "en")
    bundle = synthesize("Why did revenue drop this month?", inv, usage=None)
    assert bundle["method"] == "offline" and bundle["summary_from_llm"] is False
    md = bundle["answer"]
    assert md.startswith("**Bottom line:**")
    assert "### Key evidence" in md and "### Synthesis" in md
    assert "$296,317.30" in md and "$438,691.81" in md and "-$142,374.51" in md and "32.5%" in md
    assert "Laptops" in md and "NovaBook Pro 14" in md and "29.27%" in md
    assert "out of stock" in md.lower()
    assert "The evidence supports:" in md and "Ruled out by the data:" in md
    # one bullet per non-headline finding shown
    bullets = [ln for ln in md.splitlines() if ln.startswith("- **")]
    assert 8 <= len(bullets) <= 9
    # next steps are concrete and tied to the detected scenarios
    steps = bundle["next_steps"]
    assert 2 <= len(steps) <= 4
    assert any("inventory" in s.lower() for s in steps)
    assert any("refund" in s.lower() or "quality" in s.lower() for s in steps)
    assert any("mobile" in s.lower() for s in steps)
    assert len(bundle["suggestions"]) == 5


def test_offline_answer_persian() -> None:
    inv = run_investigation("چرا درآمد این ماه افت کرد؟", "revenue_drop", "fa")
    bundle = offline_answer(inv)
    md = bundle["answer"]
    assert md.startswith("**خلاصه:**")
    assert "### شواهد کلیدی" in md and "### جمع‌بندی" in md
    assert "$296,317.30" in md and "$438,691.81" in md
    assert "ژوئن 2026" in md and "مه 2026" in md
    assert any("موجودی" in s for s in bundle["next_steps"])
    assert any("موبایل" in s for s in bundle["next_steps"])


def test_bottom_line_per_focus_mentions_relevant_levels() -> None:
    inv_cat = run_investigation("Why did Laptops revenue decline in June 2026?", "category", "en")
    bl = bottom_line("en", inv_cat["facts"], "category")
    assert "$211,984.16" in bl and "$111,560.23" in bl and "47.4%" in bl

    inv_profit = run_investigation("Why did gross profit fall in June 2026?", "profit", "en")
    bl = bottom_line("en", inv_profit["facts"], "profit")
    assert "$141,451.81" in bl and "$85,042.30" in bl and "39.9%" in bl

    inv_conv = run_investigation("Why did mobile conversion drop?", "conversion", "en")
    bl = bottom_line("en", inv_conv["facts"], "conversion")
    assert "2.04%" in bl and "1.45%" in bl and "26.61%" in bl and "20.35%" in bl


def test_key_numbers_block_comes_from_facts_and_works_in_both_languages() -> None:
    from app.agents.synthesizer import key_numbers_section

    inv = run_investigation("Why did revenue drop this month?", "revenue_drop", "en")
    md = offline_answer(inv)["answer"]
    assert "### Key numbers" in md
    for needle in (
        "$296,317.30", "$438,691.81", "70.5%", "$18,918.77", "29.27%", "1.45%",
        "$13,995.49", "$5,414.72", "80.2%", "67.5%", "out of stock",
        "34,529", "$15,170.80", "$4,168.06", "26.98%", "31.94%",
    ):
        assert needle in md, needle
    sec = key_numbers_section(inv)
    assert sec.startswith("### Key numbers")
    assert all(line.startswith("- ") for line in sec.splitlines() if line and not line.startswith("#"))

    inv_fa = run_investigation("چرا درآمد این ماه افت کرد؟", "revenue_drop", "fa")
    md_fa = offline_answer(inv_fa)["answer"]
    assert "### اعداد کلیدی" in md_fa
    assert "$296,317.30" in md_fa and "$438,691.81" in md_fa and "70.5%" in md_fa


def test_key_numbers_selection_rule_is_data_driven() -> None:
    import copy

    from app.agents.synthesizer import key_numbers_lines

    inv = run_investigation("Why did revenue drop this month?", "revenue_drop", "en")
    mod = copy.deepcopy(inv)
    F = mod["facts"]
    for c in F["categories"]:
        c["change"] = 10.0
        c["pct"] = 0.0
    target = next(c for c in F["categories"] if c["name"] == "Monitors")
    target.update({"change": -999.0, "pct": -12.3, "share_of_change": 44.4, "prev_net": 1111.0, "cur_net": 222.0})
    F["products"]["decliners"][0] = {
        "name": "Test Widget", "category": "Monitors", "cur": 5.0, "prev": 50.0, "change": -45.0, "pct": -90.0,
    }
    for c in F["refunds"]["by_category"]:
        c["cur"] = 1.0
        c["share_of_refunds"] = 0.0
    ref_target = F["refunds"]["by_category"][1]
    ref_target["name"] = "Audio"
    ref_target.update({"cur": 999.0, "prev": 10.0, "share_of_refunds": 33.3})
    F["refunds"]["top_product"] = {"name": "Test Widget", "category": "Monitors", "count": 2, "amount": 12.34, "avg": 6.17}
    F["cancellations"]["other"]["rate_pp"] = 99.0
    F["cancellations"]["other"]["rate_cur"] = 55.5
    F["cancellations"]["other"]["rate_prev"] = 1.0
    F["cancellations"]["other"]["cancelled_cur"] = 7
    F["cancellations"]["other"]["orders_cur"] = 21
    F["cancellations"]["top_other_reason"] = {"reason": "changed_mind", "other": 5}

    text = "\n".join(key_numbers_lines("en", mod))
    assert "Largest category drag: Monitors: $1,111.00 → $222.00" in text
    assert "Largest product decline: Test Widget: $50.00 → $5.00" in text
    assert "Largest refund category: Audio: $999.00" in text
    assert "Top refunded product: Test Widget: 2 refunds, $12.34" in text
    assert "Other-order cancellations: rate 1.00% → 55.50%; 7 of 21 orders cancelled" in text
    assert "Top cancellation reason: changed mind: 5 orders" in text


def test_llm_analytical_answer_also_gets_computed_key_numbers(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.agents import synthesizer
    from app.agents.llm import UsageTracker
    from app.config import settings

    inv = run_investigation("Why did revenue drop this month?", "revenue_drop", "en")
    monkeypatch.setattr(settings, "llm_api_key", "test-key")
    monkeypatch.setattr(
        synthesizer, "_llm_synthesize",
        lambda question, investigation, usage: {
            "answer": "**Bottom line:** LLM draft without every figure.",
            "next_steps": ["Check stock."],
        },
    )
    out = synthesize("Why did revenue drop this month?", inv, UsageTracker())
    assert out["method"] == "llm" and out["summary_from_llm"] is True
    assert out["answer"].startswith("**Bottom line:** LLM draft without every figure.")
    assert "### Key numbers" in out["answer"]
    assert "$296,317.30" in out["answer"] and "70.5%" in out["answer"] and "29.27%" in out["answer"]
