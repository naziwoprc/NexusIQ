"""Investigator agent: runs the guarded diagnostic checks and assembles the evidence bundle.

Pipeline inside this module:
1. (LLM mode only) ask the LLM planner which focus/checks to emphasise, then fall back safely.
2. Run every diagnostic check through `execute_sql` (guard + read-only role + timeout).
3. Build facts, findings, hypotheses, scenario tags and chart specs.
"""
from __future__ import annotations

from typing import Any

from app.agents.checks import CHECK_DEFS, build_check_sql, yoy_for
from app.agents.facts import FOCUS_CHARTS, build_charts, build_facts
from app.agents.findings import build_findings
from app.agents.hypotheses import build_hypotheses
from app.agents.llm import LLMError, UsageTracker, llm_json
from app.agents.prompts import INVESTIGATOR_SYSTEM, render_investigator_user
from app.agents.timeparse import Period, latest_month, previous_month
from app.config import settings
from app.sqlguard.executor import QueryExecutionError, execute_sql
from app.sqlguard.guard import GuardError

FOCUS_TOPIC_ORDER: dict[str, list[str]] = {
    "revenue_drop": [
        "headline", "category", "products", "cancellation", "cancel_reasons", "refund", "refund_product",
        "refund_reason", "conversion", "checkout_completion", "refund_product_reason", "payment", "tickets",
        "traffic", "mix_aov", "profit", "yoy", "region_segment",
    ],
    "general": [
        "headline", "category", "products", "cancellation", "cancel_reasons", "refund", "refund_product",
        "refund_reason", "conversion", "checkout_completion", "refund_product_reason", "payment", "tickets",
        "traffic", "mix_aov", "profit", "yoy", "region_segment",
    ],
    "profit": ["profit", "headline", "refund", "category", "products", "mix_aov", "cancellation", "conversion", "checkout_completion", "payment", "tickets", "refund_reason"],
    "category": ["category", "products", "cancellation", "cancel_reasons", "refund", "refund_product", "refund_reason", "refund_product_reason", "conversion", "checkout_completion", "headline"],
    "conversion": ["conversion", "checkout_completion", "headline", "payment", "tickets", "traffic", "mix_aov", "cancellation", "cancel_reasons", "refund"],
    "traffic": ["traffic", "conversion", "checkout_completion", "payment", "headline"],
    "refunds": ["refund", "refund_product", "refund_reason", "refund_product_reason", "headline", "category", "cancellation", "conversion"],
    "product_refunds": ["refund_product_reason", "refund_product", "refund_reason", "refund", "headline", "category", "cancellation"],
    "cancellations": ["cancellation", "cancel_reasons", "headline", "category", "products", "refund", "conversion", "payment", "tickets"],
}

NARRATIVE_BULLETS: dict[str, int] = {
    "revenue_drop": 9, "general": 9, "profit": 7, "category": 6, "conversion": 6, "traffic": 4,
    "refunds": 6, "product_refunds": 6, "cancellations": 6,
}


class InvestigationError(RuntimeError):
    """Raised when the investigation cannot be completed (e.g. core checks failed)."""


def run_checks(cur: Period, prev: Period, yoy: Period) -> tuple[list[dict[str, Any]], dict[str, list[dict[str, Any]]]]:
    """Run every diagnostic check; returns (trace records, rows by check id)."""
    records: list[dict[str, Any]] = []
    rows_by_id: dict[str, list[dict[str, Any]]] = {}

    def execute(cid: str, sql: str) -> None:
        cdef = CHECK_DEFS[cid]
        rec: dict[str, Any] = {"id": cid, "title": cdef.title, "purpose": cdef.purpose, "sql": sql, "ok": False}
        try:
            qr = execute_sql(sql, max_rows=250)
            rec.update({"ok": True, "row_count": qr.row_count, "duration_ms": qr.duration_ms, "truncated": qr.truncated})
            rows_by_id[cid] = qr.rows
        except (GuardError, QueryExecutionError) as exc:
            rec.update({"row_count": 0, "duration_ms": 0.0, "error": f"[{exc.code}] {exc.message}"[:300]})
        records.append(rec)

    for cid in CHECK_DEFS:
        if cid == "refund_top_reasons":
            continue
        execute(cid, build_check_sql(cid, cur, prev, yoy_period=yoy))

    top_rows = rows_by_id.get("refund_top_products") or []
    top_product = top_rows[0].get("product") if top_rows else None
    if top_product:
        execute("refund_top_reasons", build_check_sql("refund_top_reasons", cur, prev, top_product=top_product, yoy_period=yoy))
    else:
        cdef = CHECK_DEFS["refund_top_reasons"]
        records.append({"id": "refund_top_reasons", "title": cdef.title, "purpose": cdef.purpose, "sql": "", "ok": False, "row_count": 0, "duration_ms": 0.0, "error": "skipped: no refunded products"})

    order = list(CHECK_DEFS)
    records.sort(key=lambda r: order.index(r["id"]))
    return records, rows_by_id


def run_investigation(
    question: str,
    focus: str,
    language: str,
    usage: UsageTracker | None = None,
) -> dict[str, Any]:
    """Execute the diagnostic checks for a 'why' question and build the evidence bundle."""
    if focus not in FOCUS_TOPIC_ORDER:
        focus = "revenue_drop"
    planner_note: str | None = None
    requested_checks: list[str] = []

    # Optional LLM planner: it may refine the focus (the full check battery always runs, so
    # every number in the narrative is grounded in executed SQL regardless of the plan).
    if settings.llm_enabled and usage is not None:
        try:
            plan = llm_json(INVESTIGATOR_SYSTEM, render_investigator_user(question), usage, max_output_tokens=500)
            llm_focus = str(plan.get("focus") or "").lower()
            if llm_focus in FOCUS_TOPIC_ORDER:
                if llm_focus != focus:
                    planner_note = f"LLM planner changed focus: {focus} → {llm_focus}"
                focus = llm_focus
            checks = plan.get("checks") or []
            if isinstance(checks, list):
                requested_checks = [str(c) for c in checks if c in CHECK_DEFS]
            hyps = plan.get("hypotheses") or []
            if isinstance(hyps, list) and hyps:
                planner_note = (planner_note + "; " if planner_note else "") + "Planner hypotheses: " + "; ".join(str(h)[:120] for h in hyps[:4])
        except LLMError as exc:
            planner_note = f"LLM planner unavailable ({str(exc)[:80]}); using deterministic check set."

    cur = latest_month()
    prev = previous_month()
    yoy = yoy_for(cur)
    checks, rows_by_id = run_checks(cur, prev, yoy)
    if "headline" not in rows_by_id or "category" not in rows_by_id:
        errors = "; ".join(f"{c['id']}: {c.get('error', 'failed')}" for c in checks if not c["ok"])[:400]
        raise InvestigationError(f"Core diagnostic checks failed: {errors}")

    F = build_facts(rows_by_id, cur, prev, yoy)
    all_findings = build_findings(language, F)
    by_id = {f["id"]: f for f in all_findings}
    order = FOCUS_TOPIC_ORDER[focus]
    findings = [by_id[fid] for fid in order if fid in by_id]
    hypotheses = build_hypotheses(language, F, focus)
    charts_by_id = build_charts(rows_by_id, F)
    charts = [charts_by_id[cid] for cid in FOCUS_CHARTS.get(focus, FOCUS_CHARTS["general"]) if cid in charts_by_id]

    return {
        "focus": focus,
        "language": language,
        "period": {"label": cur.label, "start": cur.start.isoformat(), "end": cur.end_incl.isoformat(), "key": cur.key},
        "previous": {"label": prev.label, "start": prev.start.isoformat(), "end": prev.end_incl.isoformat(), "key": prev.key},
        "yoy_period": {"label": yoy.label, "start": yoy.start.isoformat(), "end": yoy.end_incl.isoformat(), "key": yoy.key},
        "facts": F,
        "findings": findings,
        "all_findings_count": len(findings),
        "hypotheses": hypotheses,
        "scenarios": F.get("scenarios", []),
        "charts": charts,
        "charts_by_id": charts_by_id,
        "checks": checks,
        "check_results": rows_by_id,
        "planner_note": planner_note,
        "requested_checks": requested_checks,
        "narrative_bullets": NARRATIVE_BULLETS.get(focus, 9),
    }
