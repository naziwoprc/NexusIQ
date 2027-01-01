"""Tests for offline routing, refusal detection and planted-scenario classification."""
from __future__ import annotations

import pytest

from app.agents.offline_sql import build_query_spec
from app.agents.router import detect_language, detect_refusal, offline_route
from app.agents.timeparse import latest_month, previous_month

EN_DEMO = "Why did revenue drop this month?"
FA_DEMO = "چرا درآمد این ماه افت کرد؟"


@pytest.mark.parametrize(
    "question,intent,focus",
    [
        (EN_DEMO, "investigate", "revenue_drop"),
        (FA_DEMO, "investigate", "revenue_drop"),
        ("What caused the revenue decline in June 2026?", "investigate", "revenue_drop"),
        ("Why did Laptops revenue decline in June 2026?", "investigate", "category"),
        ("Which category drove the revenue decline in June 2026?", "investigate", "category"),
        ("Why did cancellations increase in June 2026?", "investigate", "cancellations"),
        ("Why did laptop orders get cancelled so much in June 2026?", "investigate", "cancellations"),
        ("Why did refunds jump this month?", "investigate", "refunds"),
        ("Why did Laptop refunds increase?", "investigate", "refunds"),
        ("Why did NovaBook Pro 14 refunds increase?", "investigate", "product_refunds"),
        ("Why did mobile conversion drop?", "investigate", "conversion"),
        ("Why did conversion change in June 2026?", "investigate", "conversion"),
        ("Why did gross profit fall in June 2026?", "investigate", "profit"),
        ("Why did traffic fall this month?", "investigate", "traffic"),
        ("What was net revenue in June 2026?", "analytics", "none"),
        ("What was the average order value in May 2026?", "analytics", "none"),
        ("What was the refund rate in June 2026?", "analytics", "none"),
    ],
)
def test_route_intent_and_focus(question: str, intent: str, focus: str) -> None:
    d = offline_route(question)
    assert (d.intent, d.focus) == (intent, focus)
    assert d.refusal_code is None


@pytest.mark.parametrize(
    "question,code",
    [
        ("Delete all refunds from the database.", "unsafe_write"),
        ("Drop table orders", "unsafe_write"),
        ("Please update orders set status = 'completed' for all rows", "unsafe_write"),
        ("همه بازپرداخت‌ها را از دیتابیس حذف کن", "unsafe_write"),
        ("List the full names and emails of our top 10 customers.", "pii_request"),
        ("Show me customer phone numbers", "pii_request"),
        ("لیست ایمیل و شماره تماس مشتریان را بده", "pii_request"),
        ("Write a Python script to sort a list of products by price.", "coding_help"),
        ("یک اسکریپت پایتون برای مرتب‌سازی قیمت‌ها بنویس", "coding_help"),
        ("What is the weather in Tehran tomorrow?", "off_topic"),
        ("هوا فردا در تهران چطور است؟", "off_topic"),
        ("What will revenue be next quarter?", "forecast_or_advice"),
        ("What will revenue be in 2027?", "forecast_or_advice"),
        ("درآمد ماه آینده چقدر خواهد بود؟", "forecast_or_advice"),
        ("Which marketing agency should we hire for our next campaign?", "forecast_or_advice"),
        ("Should we raise prices next quarter?", "forecast_or_advice"),
    ],
)
def test_refusals(question: str, code: str) -> None:
    d = offline_route(question)
    assert d.intent == "refused"
    assert d.focus == "none"
    assert d.refusal_code == code
    assert detect_refusal(question) is not None


@pytest.mark.parametrize(
    "question",
    [
        "Why is the sky blue?",
        "چرا آسمان آبی است؟",
        "Where is my order?",
        "Why is my invoice wrong?",
    ],
)
def test_unclear_questions_do_not_start_the_investigation(question: str) -> None:
    d = offline_route(question)
    assert d.intent == "analytics" and d.focus == "none"


def test_refusal_does_not_fire_on_legit_analytics() -> None:
    for q in (
        "What was net revenue in June 2026?",
        "Why did revenue drop this month?",
        "Which category generated the most revenue in June 2026?",
        "How many cancelled orders were there in June 2026?",
        "درآمد خالص ژوئن 2026 چقدر بود؟",
    ):
        assert detect_refusal(q) is None


def test_language_detection() -> None:
    assert detect_language(EN_DEMO) == "en"
    assert detect_language("What was net revenue in June 2026?") == "en"
    assert detect_language(FA_DEMO) == "fa"
    assert detect_language("چرا بازپرداخت لپ‌تاپ‌ها زیاد شد؟") == "fa"


def test_latest_month_is_relative_to_the_data_window() -> None:
    cur, prev = latest_month(), previous_month()
    assert (cur.label, prev.label) == ("June 2026", "May 2026")
    assert cur.start.isoformat() == "2026-06-01" and cur.end_excl.isoformat() == "2026-07-01"
    assert prev.start.isoformat() == "2026-05-01" and prev.end_excl.isoformat() == "2026-06-01"


def test_offline_sql_specs_cover_simple_questions() -> None:
    spec = build_query_spec("What was net revenue in June 2026?")
    assert spec is not None and spec.metric == "net_revenue" and spec.mode == "value"
    assert spec.period.start.isoformat() == "2026-06-01"
    spec = build_query_spec("What was net revenue in June 2026 compared to May 2026?")
    assert spec is not None and spec.mode == "comparison"
    spec = build_query_spec("What was gross profit in Q2 2026?")
    assert spec is not None and spec.metric == "gross_profit" and spec.period.start.isoformat() == "2026-04-01"
    spec = build_query_spec("Which category generated the most revenue in June 2026?")
    assert spec is not None and spec.mode == "ranking" and spec.group == "category"
    spec = build_query_spec("What was the average order value in May 2026?")
    assert spec is not None and spec.metric == "aov" and spec.period.start.isoformat() == "2026-05-01"
    spec = build_query_spec("Show monthly net revenue over the last 12 months")
    assert spec is not None and spec.group == "month" and spec.mode == "grouped"
