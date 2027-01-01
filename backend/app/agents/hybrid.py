"""Hybrid policy + warehouse templates.

Only the two schema-confirmed hybrid families are supported:

* ``free_shipping_threshold``: the shipping policy's $99 free-shipping threshold compared
  with completed orders (order-level ``SUM(order_items.line_total)``).
* ``refund_processing_sla``: the refund policy's 24-hour processing SLA for approved
  refunds compared with ``refunds.requested_at`` / ``refunds.refunded_at``.

Both queries are fixed templates (no free-form LLM SQL), go through the same static SQL
guard and read-only executor as every other query, and cite the matching policy chunk
from the corpus metadata. The policy chunk is looked up by key/section, so hybrid
questions keep working even when the optional embedding runtime is not installed.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

from app.agents.findings import localize_label
from app.agents.policy import build_sources, excerpt_from_chunk, with_sources
from app.agents.timeparse import Period, latest_month, resolve_period
from app.rag.policy_rules import (
    FREE_SHIPPING_THRESHOLD_USD,
    HYBRID_POLICY_TARGETS,
    REFUND_PROCESSING_SLA_HOURS,
)
from app.rag.text import normalize_text
from app.services.formatting import format_money, format_number

_PERSIAN_MONTHS: dict[str, str] = {
    "ژانویه": "January",
    "فوریه": "February",
    "مارس": "March",
    "آوریل": "April",
    "مه": "May",
    "ژوئن": "June",
    "ژوئیه": "July",
    "جولای": "July",
    "اوت": "August",
    "سپتامبر": "September",
    "اکتبر": "October",
    "نوامبر": "November",
    "دسامبر": "December",
}

HYBRID_ANSWER_ERRORS: dict[str, str] = {
    "en": "I couldn't complete the warehouse check for this hybrid policy question. Please try again.",
    "fa": "انجام بررسی انبار برای این پرسش ترکیبی سیاست و داده ممکن نشد. لطفاً دوباره تلاش کنید.",
}


def _lang(language: str | None) -> str:
    return "fa" if language == "fa" else "en"


def _lit(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def normalize_period_text(question: str) -> str:
    """Normalise digits/ZWNJ and translate Persian month names for the shared period parser."""
    text = normalize_text(question or "")
    for fa_name, en_name in _PERSIAN_MONTHS.items():
        text = re.sub(
            rf"(?<![\u0600-\u06FF]){re.escape(fa_name)}(?![\u0600-\u06FF])",
            en_name,
            text,
        )
    return text


def resolve_hybrid_period(question: str) -> tuple[Period, bool]:
    """Return ``(period, defaulted)``; questions without a period use the latest month."""
    period = resolve_period(normalize_period_text(question), default=None)
    if period is None:
        return latest_month(), True
    return period, False


def build_hybrid_sql(template: str, period: Period) -> str:
    """Fixed, guarded SQL template for one of the two supported hybrid questions."""
    if template not in HYBRID_POLICY_TARGETS:
        raise ValueError(f"unsupported hybrid template: {template!r}")
    start = _lit(period.start.isoformat())
    end = _lit(period.end_excl.isoformat())
    if template == "free_shipping_threshold":
        threshold = int(FREE_SHIPPING_THRESHOLD_USD)
        return (
            "WITH order_totals AS (\n"
            "  SELECT o.order_id AS order_id, SUM(oi.line_total) AS merchandise_total\n"
            "  FROM orders o\n"
            "  JOIN order_items oi ON oi.order_id = o.order_id\n"
            f"  WHERE o.order_date >= {start} AND o.order_date < {end}\n"
            "    AND o.status = 'completed'\n"
            "  GROUP BY o.order_id\n"
            ")\n"
            "SELECT\n"
            "  COUNT(*) AS completed_orders,\n"
            f"  SUM(CASE WHEN merchandise_total >= {threshold} THEN 1 ELSE 0 END) AS qualifying_orders,\n"
            f"  ROUND(100.0 * SUM(CASE WHEN merchandise_total >= {threshold} THEN 1 ELSE 0 END) "
            "/ NULLIF(COUNT(*), 0), 2) AS qualifying_share_pct\n"
            "FROM order_totals"
        )
    hours = int(REFUND_PROCESSING_SLA_HOURS)
    return (
        "SELECT\n"
        "  COUNT(*) AS approved_refunds,\n"
        f"  SUM(CASE WHEN r.refunded_at IS NOT NULL AND "
        f"r.refunded_at <= r.requested_at + INTERVAL '{hours} hours' THEN 1 ELSE 0 END) AS within_sla,\n"
        f"  SUM(CASE WHEN r.refunded_at IS NOT NULL AND "
        f"r.refunded_at > r.requested_at + INTERVAL '{hours} hours' THEN 1 ELSE 0 END) AS late_refunds,\n"
        "  SUM(CASE WHEN r.refunded_at IS NULL THEN 1 ELSE 0 END) AS unprocessed_refunds,\n"
        f"  ROUND(100.0 * SUM(CASE WHEN r.refunded_at IS NOT NULL AND "
        f"r.refunded_at <= r.requested_at + INTERVAL '{hours} hours' THEN 1 ELSE 0 END) "
        "/ NULLIF(COUNT(*), 0), 2) AS within_sla_pct,\n"
        f"  ROUND(100.0 * SUM(CASE WHEN r.refunded_at IS NOT NULL AND "
        f"r.refunded_at > r.requested_at + INTERVAL '{hours} hours' THEN 1 ELSE 0 END) "
        "/ NULLIF(COUNT(*), 0), 2) AS late_pct\n"
        "FROM refunds r\n"
        "WHERE r.status = 'approved'\n"
        f"  AND r.requested_at >= {start} AND r.requested_at < {end}"
    )


def hybrid_title(template: str) -> str:
    if template == "free_shipping_threshold":
        return "Orders meeting the free-shipping threshold"
    return "Approved refunds on time vs late (24-hour SLA)"


def _num(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def hybrid_answer_body(template: str, language: str, period: Period, rows: list[dict[str, Any]]) -> str:
    """Localized deterministic answer from the guarded SQL row and policy rule [1]."""
    lang = _lang(language)
    row = rows[0] if rows else {}
    period_label = localize_label(period.label, fa=(lang == "fa"))
    if template == "free_shipping_threshold":
        threshold = int(FREE_SHIPPING_THRESHOLD_USD)
        completed = int(_num(row.get("completed_orders")))
        qualifying = int(_num(row.get("qualifying_orders")))
        share = row.get("qualifying_share_pct")
        if lang == "fa":
            lead = (
                f"طبق سیاست ارسال TechStore، هزینه ارسال استاندارد برای سفارش‌هایی که جمع کالاهای آن‌ها "
                f"دست‌کم {format_money(threshold, cents=False)} است رایگان می‌شود [1]."
            )
            if completed <= 0 or share is None:
                return f"{lead}\n\nدر {period_label} هیچ سفارش تکمیل‌شده‌ای ثبت نشده است."
            return (
                f"{lead}\n\nدر {period_label}، از {format_number(completed)} سفارش تکمیل‌شده، "
                f"{format_number(qualifying)} سفارش ({format_number(share, 2)}%) جمع کالای حداقل "
                f"{format_money(threshold, cents=False)} داشتند."
            )
        lead = (
            f"Under the TechStore shipping policy, standard shipping is free when an order's "
            f"merchandise total is at least {format_money(threshold, cents=False)} [1]."
        )
        if completed <= 0 or share is None:
            return f"{lead}\n\nThere were no completed orders in {period_label}."
        return (
            f"{lead}\n\nIn {period_label}, {format_number(qualifying)} of {format_number(completed)} "
            f"completed orders ({format_number(share, 2)}%) had a merchandise total of at least "
            f"{format_money(threshold, cents=False)}."
        )

    # refund_processing_sla
    hours = int(REFUND_PROCESSING_SLA_HOURS)
    approved = int(_num(row.get("approved_refunds")))
    within = int(_num(row.get("within_sla")))
    unprocessed = int(_num(row.get("unprocessed_refunds")))
    share = row.get("within_sla_pct")
    if row.get("late_refunds") is None:
        late = max(approved - within - unprocessed, 0)
    else:
        late = int(_num(row.get("late_refunds")))
    late_share = row.get("late_pct")
    if late_share is None and approved > 0:
        late_share = round(100.0 * late / approved, 2)
    if lang == "fa":
        lead = (
            f"طبق سیاست بازپرداخت TechStore، بازپرداخت‌های تأییدشده حداکثر تا {hours} ساعت پس از "
            "ثبت درخواست بازپرداخت صادر می‌شوند [1]."
        )
        if approved <= 0 or share is None:
            return f"{lead}\n\nدر {period_label} هیچ بازپرداخت تأییدشده‌ای ثبت نشده است."
        body = (
            f"{lead}\n\nدر {period_label}، از {format_number(approved)} بازپرداخت تأییدشده، "
            f"{format_number(within)} مورد ({format_number(share, 2)}%) به‌موقع و حداکثر ظرف {hours} ساعت "
            f"صادر شده‌اند و {format_number(late)} مورد ({format_number(late_share or 0, 2)}%) دیرتر از این مهلت صادر شده‌اند."
        )
        if unprocessed > 0:
            body += f" {format_number(unprocessed)} مورد نیز هنوز صادر نشده‌اند."
        return body
    lead = (
        f"Under the TechStore refund policy, approved refunds are issued within {hours} hours "
        "of the refund request [1]."
    )
    if approved <= 0 or share is None:
        return f"{lead}\n\nThere were no approved refunds in {period_label}."
    body = (
        f"{lead}\n\nIn {period_label}, of {format_number(approved)} approved refunds, "
        f"{format_number(within)} ({format_number(share, 2)}%) were issued on time within {hours} hours, "
        f"and {format_number(late)} ({format_number(late_share or 0, 2)}%) were issued late after the {hours}-hour deadline."
    )
    if unprocessed > 0:
        body += f" {format_number(unprocessed)} approved refunds have not been issued yet."
    return body


def plan_hybrid(template: str, question: str, language: str) -> dict[str, Any]:
    """Parse the period and build the fixed SQL for ``template`` (no DB access)."""
    if template not in HYBRID_POLICY_TARGETS:
        raise ValueError(f"unsupported hybrid template: {template!r}")
    period, defaulted = resolve_hybrid_period(question)
    target = HYBRID_POLICY_TARGETS[template]
    return {
        "template": template,
        "language": _lang(language),
        "period": {
            "start": period.start.isoformat(),
            "end": period.end_excl.isoformat(),
            "label": period.label,
            "key": period.key,
            "kind": period.kind,
        },
        "period_defaulted": defaulted,
        "sql": build_hybrid_sql(template, period),
        "title": hybrid_title(template),
        "policy_target": dict(target),
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }


def hybrid_answer(
    template: str,
    language: str,
    plan: dict[str, Any],
    rows: list[dict[str, Any]],
    policy_chunk: Any,
    question: str,
) -> dict[str, Any]:
    """Build the deterministic answer, structured sources and citation metadata."""
    lang = _lang(language)
    p = plan["period"]
    period = Period(
        start=datetime.fromisoformat(p["start"]).date(),
        end_excl=datetime.fromisoformat(p["end"]).date(),
        label=p["label"],
        key=p["key"],
        kind=p.get("kind", "custom"),
    )
    body = hybrid_answer_body(template, lang, period, rows)
    excerpt = excerpt_from_chunk(policy_chunk, index=1)
    sources = build_sources(body, [excerpt], question)
    return {
        "answer": with_sources(body, sources, lang),
        "body": body,
        "sources": sources,
        "answerable": True,
        "excerpt": excerpt,
        "period": plan["period"],
        "used_chunks": sorted({src["chunk_id"] for src in sources}),
        "method": "offline",
    }


def hybrid_error_answer(language: str) -> str:
    return HYBRID_ANSWER_ERRORS[_lang(language)]
