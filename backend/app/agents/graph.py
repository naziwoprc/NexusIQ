"""LangGraph orchestration for NexusIQ's copilot.

    START -> router --+--> refuse -----------------------------+--> verifier -> finalize -> END
                      +--> analytics --------------------------+
                      +--> investigator -> synthesizer -------+

Every path goes through the verifier and the finalize node (which persists the run).
Nodes only reach the warehouse through the guarded SQL tool (`execute_sql`).
Server-Sent Events are emitted through a context-local callback so the same graph
serves both the JSON endpoint and the streaming endpoint.
"""
from __future__ import annotations

import contextvars
import json
import operator
import time
import uuid
from datetime import datetime, timezone
from typing import Annotated, Any, Callable, TypedDict

from langgraph.graph import END, START, StateGraph

from app.agents.analytics import _answer_markdown, fmt_value, run_analytics
from app.agents.findings import build_findings
from app.agents.investigator import InvestigationError, run_investigation
from app.agents.llm import UsageTracker
from app.agents.refusals import refusal_bundle
from app.agents.router import RouteDecision, route_question
from app.agents.synthesizer import offline_answer, synthesize
from app.agents.verifier import verify_answer
from app.config import settings

EmitFn = Callable[[str, dict[str, Any]], None]
_emitter: contextvars.ContextVar[EmitFn | None] = contextvars.ContextVar("nexusiq_emitter", default=None)


def emit(event: str, data: dict[str, Any]) -> None:
    cb = _emitter.get()
    if cb is not None:
        try:
            cb(event, data)
        except Exception:
            pass


def new_run_id() -> str:
    return "run_" + uuid.uuid4().hex[:16]


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _step(
    agent: str, step: str, status: str, title: str, detail: str = "", duration_ms: float = 0.0,
    **meta: Any,
) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "agent": agent, "step": step, "status": status, "title": title, "detail": detail,
        "duration_ms": round(float(duration_ms), 2), "meta": meta or {},
    }
    emit("trace", entry)
    return entry


class CopilotState(TypedDict, total=False):
    run_id: str
    conversation_id: str
    question: str
    history: list[dict[str, str]]
    language: str
    usage: UsageTracker
    route: dict[str, Any]
    intent: str
    focus: str
    refusal: dict[str, Any] | None
    analytics: dict[str, Any] | None
    investigation: dict[str, Any] | None
    answer: str
    method: str
    next_steps: list[str]
    suggestions: list[str]
    charts: list[dict[str, Any]]
    findings: list[dict[str, Any]]
    hypotheses: list[dict[str, Any]]
    scenarios: list[str]
    query: dict[str, Any] | None
    sql: list[dict[str, Any]]
    trace: Annotated[list[dict[str, Any]], operator.add]
    verification: dict[str, Any]
    llm_fallback: bool
    error: str | None
    persisted: bool
    payload: dict[str, Any]


# --------------------------------------------------------------------------- nodes
def route_node(state: CopilotState) -> dict[str, Any]:
    t0 = time.perf_counter()
    question = state["question"]
    usage = UsageTracker()
    decision: RouteDecision = route_question(question, usage)
    route = decision.to_dict()
    emit("route", route)
    status = "refused" if decision.intent == "refused" else "ok"
    detail = decision.reason
    if decision.intent == "refused":
        detail = f"{decision.reason} (code: {decision.refusal_code})"
    trace = [
        _step(
            "router", "intent", status, f"Intent: {decision.intent}" + (f" · focus: {decision.focus}" if decision.intent == "investigate" else ""),
            detail, (time.perf_counter() - t0) * 1000,
            intent=decision.intent, focus=decision.focus, method=decision.method, confidence=decision.confidence,
            refusal_code=decision.refusal_code,
        )
    ]
    return {
        "usage": usage, "route": route, "language": decision.language, "intent": decision.intent,
        "focus": decision.focus, "trace": trace,
    }


def refuse_node(state: CopilotState) -> dict[str, Any]:
    t0 = time.perf_counter()
    route = state["route"]
    code = route.get("refusal_code") or "off_topic"
    bundle = refusal_bundle(state.get("language", "en"), code)
    answer = f"**{bundle['title']}**\n\n{bundle['message']}"
    trace = [
        _step(
            "refusal", "respond", "refused", bundle["title"], f"Refusal code: {code}",
            (time.perf_counter() - t0) * 1000, code=code,
        )
    ]
    return {
        "refusal": bundle, "answer": answer, "method": "refused", "next_steps": bundle["next_steps"],
        "suggestions": bundle["suggestions"], "charts": [], "findings": [], "hypotheses": [],
        "scenarios": [], "query": None, "sql": [], "trace": trace,
    }


def _query_payload(outcome: dict[str, Any]) -> dict[str, Any]:
    return {
        "title": outcome["title"], "mode": outcome["mode"], "unit": outcome["unit"],
        "metric": outcome["metric"], "metric_label": outcome["metric_label"],
        "columns": outcome["columns"], "rows": outcome["rows"], "row_count": outcome["row_count"],
        "truncated": outcome["truncated"], "duration_ms": outcome["duration_ms"], "group": outcome.get("group"),
        "period": outcome["period"], "comparison": outcome.get("comparison"),
    }


def _analytics_sql_entry(outcome: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": "analytics_main", "title": outcome["title"], "sql": outcome["sql"],
        "ok": outcome["mode"] != "unmatched", "duration_ms": outcome["duration_ms"], "rows": outcome["row_count"],
        "source": "analytics",
    }


def analytics_node(state: CopilotState) -> dict[str, Any]:
    t0 = time.perf_counter()
    usage: UsageTracker = state["usage"]
    outcome = run_analytics(state["question"], usage)
    q: dict[str, Any] | None = None
    sql_entry = _analytics_sql_entry(outcome)
    trace: list[dict[str, Any]] = []
    if outcome["mode"] == "unmatched":
        trace.append(
            _step(
                "analytics", "query", "unmatched", "Question could not be mapped to a supported metric",
                "No guarded SQL was executed; the answer explains the supported metrics.",
                (time.perf_counter() - t0) * 1000, method=outcome["method"],
            )
        )
    else:
        emit("sql", {"id": sql_entry["id"], "title": sql_entry["title"], "sql": sql_entry["sql"], "ok": True,
                     "source": "analytics", "rows": sql_entry["rows"]})
        q = _query_payload(outcome)
        trace.append(
            _step(
                "analytics", "query", "ok", outcome["title"],
                f"{outcome['row_count']} row(s) returned by one guarded SELECT on the read-only role.",
                (time.perf_counter() - t0) * 1000, method=outcome["method"], mode=outcome["mode"],
                query_ms=outcome["duration_ms"], guard_tables=(outcome.get("guard") or {}).get("tables", []),
            )
        )
    return {
        "analytics": outcome, "query": q, "answer": outcome["answer"], "method": outcome["method"],
        "next_steps": [], "suggestions": [], "charts": [outcome["chart"]] if outcome.get("chart") else [],
        "findings": [], "hypotheses": [], "scenarios": [], "sql": [sql_entry] if sql_entry["sql"] else [],
        "trace": trace,
    }


def investigate_node(state: CopilotState) -> dict[str, Any]:
    t0 = time.perf_counter()
    usage: UsageTracker = state["usage"]
    focus = state.get("focus") or "revenue_drop"
    try:
        inv = run_investigation(state["question"], focus, state.get("language", "en"), usage)
    except InvestigationError as exc:
        # Core checks failed: fall back to the single-query analytics path and say so in the trace.
        outcome = run_analytics(state["question"], usage)
        if outcome["mode"] == "unmatched":
            raise
        note = _step(
            "investigator", "checks", "fallback", "Investigation checks failed; fell back to a single query",
            str(exc)[:300], (time.perf_counter() - t0) * 1000,
        )
        sql_entry = _analytics_sql_entry(outcome)
        q = _query_payload(outcome) if outcome["mode"] != "unmatched" else None
        if sql_entry["sql"]:
            emit("sql", {"id": sql_entry["id"], "title": sql_entry["title"], "sql": sql_entry["sql"], "ok": True,
                         "source": "analytics", "rows": sql_entry["rows"]})
        return {
            "investigation": None, "analytics": outcome, "query": q, "focus": "general",
            "answer": outcome["answer"], "method": outcome["method"], "next_steps": [], "suggestions": [],
            "charts": [outcome["chart"]] if outcome.get("chart") else [], "findings": [], "hypotheses": [],
            "scenarios": [], "sql": [sql_entry] if sql_entry["sql"] else [], "trace": [note], "llm_fallback": True,
        }
    if focus != inv["focus"]:
        focus = inv["focus"]

    trace: list[dict[str, Any]] = []
    sql_entries: list[dict[str, Any]] = []
    for rec in inv["checks"]:
        entry = {
            "id": rec["id"], "title": rec["title"], "sql": rec["sql"], "ok": bool(rec.get("ok")),
            "duration_ms": rec.get("duration_ms", 0.0), "rows": rec.get("row_count", 0),
            "source": "investigator", "error": rec.get("error"),
        }
        if entry["sql"]:
            sql_entries.append(entry)
            emit("sql", {"id": entry["id"], "title": entry["title"], "sql": entry["sql"], "ok": entry["ok"],
                         "source": "investigator", "rows": entry["rows"]})
        trace.append(
            _step(
                "investigator", rec["id"], "ok" if rec.get("ok") else "error", rec["title"],
                (rec.get("purpose") or "") + f" · {rec.get('row_count', 0)} row(s)" if rec.get("ok") else str(rec.get("error")),
                rec.get("duration_ms", 0.0),
            )
        )
    total_ms = (time.perf_counter() - t0) * 1000
    failed = [r["id"] for r in inv["checks"] if not r.get("ok")]
    trace.append(
        _step(
            "investigator", "summary", "ok", f"Ran {len(inv['checks'])} diagnostic checks ({len(inv['checks']) - len(failed)} ok)",
            f"Focus: {inv['focus']}. Planted-scenario tags detected: {', '.join(inv['scenarios']) or 'none'}. "
            f"{len(inv['findings'])} findings, {len(inv['hypotheses'])} hypotheses." + (f" Planner note: {inv['planner_note']}" if inv.get("planner_note") else ""),
            total_ms, checks=len(inv["checks"]), failed=failed, scenarios=inv["scenarios"], focus=inv["focus"],
        )
    )
    return {
        "investigation": inv, "focus": inv["focus"], "query": None, "charts": inv["charts"],
        "findings": inv["findings"], "hypotheses": inv["hypotheses"], "scenarios": inv["scenarios"],
        "sql": sql_entries, "trace": trace,
    }


def synthesizer_node(state: CopilotState) -> dict[str, Any]:
    t0 = time.perf_counter()
    inv = state.get("investigation")
    if not inv:
        return {}
    usage: UsageTracker = state["usage"]
    syn = synthesize(state["question"], inv, usage)
    trace = [
        _step(
            "synthesizer", "draft", "ok" if syn["method"] == "offline" else "llm",
            "Answer drafted from the facts" if syn["method"] == "offline" else "Answer drafted by the LLM from evidence JSON",
            f"{len(inv['findings'])} findings, {len(inv['hypotheses'])} hypotheses, {len(inv['charts'])} charts.",
            (time.perf_counter() - t0) * 1000, method=syn["method"],
        )
    ]
    return {
        "answer": syn["answer"], "next_steps": syn["next_steps"], "suggestions": syn["suggestions"],
        "method": syn["method"], "trace": trace,
    }


def _safe_analytics_summary(outcome: dict[str, Any]) -> str:
    """Deterministic fallback summary when an LLM-written summary fails the source check."""
    title, unit = outcome["title"], outcome["unit"]
    scalar = outcome.get("scalar")
    if scalar is not None:
        return f"**{title}: {fmt_value(unit, scalar)}**"
    rows = outcome.get("rows") or []
    lines = [f"**{title}** — {len(rows)} row(s) returned:"]
    for r in rows[:8]:
        vals = ", ".join(f"{k}: {fmt_value(unit, v)}" if isinstance(v, (int, float)) and not isinstance(v, bool) else f"{k}: {v}" for k, v in r.items())
        lines.append(f"- {vals}")
    return "\n".join(lines)


def _investigation_evidence(inv: dict[str, Any]) -> list[Any]:
    ev: list[Any] = [
        inv["facts"], inv["findings"], inv["hypotheses"], inv["period"], inv["previous"], inv["yoy_period"],
    ]
    return ev


def verify_node(state: CopilotState) -> dict[str, Any]:
    t0 = time.perf_counter()
    intent = state.get("intent")
    trace: list[dict[str, Any]] = []
    verification: dict[str, Any] = {"status": "not_applicable", "checked": 0, "unverified": [], "notes": []}

    if intent == "refused":
        verification["notes"].append("Refused requests are not answered from warehouse data; no figures to verify.")
        trace.append(_step("verifier", "numbers", "skipped", "Verification not applicable to a refusal", "", 0.0))
        emit("answer", {"answer": state.get("answer", ""), "method": "refused"})
        return {"verification": verification, "trace": trace}

    if intent == "analytics":
        outcome = state.get("analytics") or {}
        if outcome.get("summary_from_llm"):
            period_label = (outcome.get("period") or {}).get("label") or ""
            comp_label = (outcome.get("comparison") or {}).get("label") or ""
            ev = [{"title": outcome.get("title"), "columns": outcome.get("columns"), "rows": outcome.get("rows")}]
            # The user's question is deliberately NOT a number source: otherwise a figure the
            # user made up ("did revenue fall 90%?") would make "Revenue fell 90%" pass.
            extra = [period_label, comp_label, outcome.get("title", "")]
            res = verify_answer(state["answer"], ev, extra_texts=extra)
            if res["status"] == "verified":
                verification = {**res, "status": "verified",
                                "notes": ["Source check: every number in the LLM summary was found in the query result."],
                                "source": "llm"}
                trace.append(_step("verifier", "numbers", "ok",
                                   f"Source check: {res['checked']} figure(s) in the LLM summary found in the query result",
                                   "Every number was found in the query result (source check, not a truth check).",
                                   (time.perf_counter() - t0) * 1000))
            else:
                fallback = _safe_analytics_summary(outcome)
                res2 = verify_answer(fallback, ev, extra_texts=extra)
                verification = {
                    **res2,
                    "status": "mismatch_fallback",
                    "draft_unverified": res["unverified"],
                    "notes": [
                        "LLM summary contained figures not traceable to the query result: "
                        + ", ".join(res["unverified"][:8]),
                        "Replaced by a deterministic summary built directly from the query result.",
                    ],
                    "source": "offline_fallback",
                }
                trace.append(_step("verifier", "numbers", "fallback",
                                   f"LLM summary rejected: {len(res['unverified'])} figure(s) without a source",
                                   "Without a source: " + ", ".join(res["unverified"][:8]), (time.perf_counter() - t0) * 1000))
                emit("answer", {"answer": fallback, "method": "offline_fallback"})
                return {"answer": fallback, "method": "offline_fallback", "llm_fallback": True,
                        "verification": verification, "trace": trace}
            emit("answer", {"answer": state["answer"], "method": state.get("method", "llm")})
        else:
            verification["notes"].append("Deterministic offline answer rendered directly from the query result.")
            trace.append(_step("verifier", "numbers", "skipped",
                               "No LLM-written figures to source-check (deterministic template from query rows)", "", 0.0))
            emit("answer", {"answer": state["answer"], "method": state.get("method", "offline")})
        return {"verification": verification, "trace": trace}

    inv = state.get("investigation")
    if not inv:
        verification["notes"].append("No investigation evidence present (analytics fallback).")
        emit("answer", {"answer": state["answer"], "method": state.get("method", "offline")})
        return {"verification": verification, "trace": trace}

    ev = _investigation_evidence(inv)
    # Period labels only — the question text is not a number source (see analytics path).
    extra = [inv["period"]["label"], inv["previous"]["label"], inv["yoy_period"]["label"]]
    res = verify_answer(state["answer"], ev, extra_texts=extra)
    llm_used = bool(state.get("method") == "llm")
    if res["status"] == "verified":
        verification = {
            **res, "status": "verified",
            "notes": [
                "Source check: every number in the LLM-written narrative was found in the evidence bundle."
                if llm_used
                else "Source check: every number in the deterministic narrative was found in the evidence bundle.",
            ],
            "source": "llm" if llm_used else "offline",
        }
        trace.append(_step("verifier", "numbers", "ok", f"Source check: {res['checked']} figure(s) found in evidence",
                           "Every number in the answer appears in the evidence (rows/facts). This checks where the "
                           "numbers come from, not whether the claims are true.",
                           (time.perf_counter() - t0) * 1000,
                           source=verification["source"]))
    elif llm_used:
        fallback = offline_answer(inv)
        res2 = verify_answer(fallback["answer"], ev, extra_texts=extra)
        if res2["status"] != "verified":
            verification = {
                **res2, "status": "needs_review", "draft_unverified": res["unverified"],
                "notes": res2["notes"] + ["Fallback narrative also had unverified figures; review before publishing."],
                "source": "offline_fallback",
            }
        else:
            verification = {
                **res2, "status": "mismatch_fallback", "draft_unverified": res["unverified"],
                "notes": [
                    "LLM narrative contained figures not traceable to the evidence: " + ", ".join(res["unverified"][:8]),
                    "Replaced by the deterministic narrative, which passes the source check.",
                ],
                "source": "offline_fallback",
            }
        trace.append(_step("verifier", "numbers", "fallback",
                           f"LLM narrative rejected: {len(res['unverified'])} figure(s) without a source; deterministic fallback used",
                           "Without a source: " + ", ".join(res["unverified"][:8]), (time.perf_counter() - t0) * 1000))
        emit("answer", {"answer": fallback["answer"], "method": "offline_fallback"})
        return {"answer": fallback["answer"], "next_steps": fallback["next_steps"], "method": "offline_fallback",
                "llm_fallback": True, "verification": verification, "trace": trace}
    else:
        verification = {
            **res, "status": "needs_review",
            "notes": ["Deterministic narrative has figures that were not found in the evidence bundle; review the formatter."],
            "source": "offline",
        }
        trace.append(_step("verifier", "numbers", "warning",
                           f"{len(res['unverified'])} figure(s) without a source",
                           "Without a source: " + ", ".join(res["unverified"][:8]), (time.perf_counter() - t0) * 1000))
    emit("answer", {"answer": state["answer"], "method": state.get("method", "offline")})
    return {"verification": verification, "trace": trace}


def _build_payload(state: CopilotState) -> dict[str, Any]:
    usage: UsageTracker = state.get("usage") or UsageTracker()
    usage_d = usage.to_dict()
    trace = state.get("trace") or []
    sql_entries = state.get("sql") or []
    checks_run = sum(1 for t in trace if t.get("agent") == "investigator" and t.get("step") not in ("summary",))
    checks_failed = sum(1 for t in trace if t.get("agent") == "investigator" and t.get("status") == "error")
    duration_ms = round(sum(float(t.get("duration_ms") or 0.0) for t in trace if t.get("agent") in ("router", "analytics", "investigator", "synthesizer", "verifier", "refusal")), 2)
    query = state.get("query")
    inv = state.get("investigation")
    period = None
    comparison = None
    if query:
        period, comparison = query.get("period"), query.get("comparison")
    elif inv:
        period, comparison = inv["period"], inv["previous"]
    return {
        "run_id": state["run_id"],
        "conversation_id": state["conversation_id"],
        "question": state["question"],
        "language": state.get("language", "en"),
        "intent": state.get("intent"),
        "focus": state.get("focus"),
        "status": "refused" if state.get("intent") == "refused" else ("error" if state.get("error") else "ok"),
        "route": state.get("route"),
        "answer": state.get("answer", ""),
        "method": state.get("method", "offline"),
        "refusal": state.get("refusal"),
        "period": period,
        "comparison": comparison,
        "query": query,
        "charts": state.get("charts") or [],
        "findings": state.get("findings") or [],
        "hypotheses": state.get("hypotheses") or [],
        "next_steps": state.get("next_steps") or [],
        "scenarios": state.get("scenarios") or [],
        "trace": trace,
        "sql": sql_entries,
        "verification": state.get("verification") or {"status": "not_applicable", "checked": 0, "unverified": [], "notes": []},
        "metrics": {
            "latency_ms": duration_ms,
            "tokens_in": usage.prompt_tokens,
            "tokens_out": usage.completion_tokens,
            "tokens": usage.total_tokens,
            "cost_usd": usage_d["cost_usd"],
            "llm_calls": usage.calls,
            "sql_count": len([s for s in sql_entries if s.get("sql")]),
            "checks_run": checks_run,
            "checks_failed": checks_failed,
            "llm_fallback": bool(state.get("llm_fallback")),
        },
        "suggestions": state.get("suggestions") or [],
        "created_at": _now_iso(),
    }


def _persist(payload: dict[str, Any]) -> bool:
    """Persist the run for the Trace page (best effort: never fails the request)."""
    try:
        from app.db import SessionLocal
        from app.models import CopilotRun

        m = payload["metrics"]
        with SessionLocal() as db:
            db.add(
                CopilotRun(
                    run_id=payload["run_id"], conversation_id=payload["conversation_id"],
                    question=payload["question"], answer=payload["answer"], intent=payload["intent"],
                    focus=payload["focus"], status=payload["status"], mode=payload["method"],
                    model=settings.llm_model if m.get("llm_calls") else "offline-engine",
                    duration_ms=int(m.get("latency_ms") or 0), tokens_in=int(m.get("tokens_in") or 0),
                    tokens_out=int(m.get("tokens_out") or 0), cost_usd=float(m.get("cost_usd") or 0.0),
                    sql_count=int(m.get("sql_count") or 0), trace=payload,
                )
            )
            db.commit()
        return True
    except Exception:
        return False


def finalize_node(state: CopilotState) -> dict[str, Any]:
    t0 = time.perf_counter()
    payload = _build_payload(state)
    persisted = _persist(payload)
    payload["persisted"] = persisted
    trace = [_step(
        "finalize", "persist", "ok" if persisted else "warning", "Run saved to the trace log" if persisted else "Run not persisted",
        "copilot_runs row written." if persisted else "Database unavailable or write failed; response still returned.",
        (time.perf_counter() - t0) * 1000,
    )]
    payload["trace"] = payload["trace"] + trace
    emit("done", payload)
    return {"payload": payload, "persisted": persisted, "trace": trace}


def _after_route(state: CopilotState) -> str:
    intent = state.get("intent")
    if intent == "refused":
        return "refuse"
    if intent == "investigate":
        return "investigate"
    return "analytics"


def build_graph():
    g = StateGraph(CopilotState)
    g.add_node("route", route_node)
    g.add_node("refuse", refuse_node)
    g.add_node("analytics", analytics_node)
    g.add_node("investigate", investigate_node)
    g.add_node("synthesize", synthesizer_node)
    g.add_node("verify", verify_node)
    g.add_node("finalize", finalize_node)
    g.add_edge(START, "route")
    g.add_conditional_edges("route", _after_route, {"refuse": "refuse", "analytics": "analytics", "investigate": "investigate"})
    g.add_edge("refuse", "verify")
    g.add_edge("analytics", "verify")
    g.add_edge("investigate", "synthesize")
    g.add_edge("synthesize", "verify")
    g.add_edge("verify", "finalize")
    g.add_edge("finalize", END)
    return g.compile()


_GRAPH = None


def get_graph():
    global _GRAPH
    if _GRAPH is None:
        _GRAPH = build_graph()
    return _GRAPH


def run_copilot(
    question: str,
    conversation_id: str | None = None,
    history: list[dict[str, str]] | None = None,
    emitter: EmitFn | None = None,
) -> dict[str, Any]:
    """Run the copilot graph end to end and return the response payload."""
    question = (question or "").strip()
    run_id = new_run_id()
    conversation_id = conversation_id or ("conv_" + uuid.uuid4().hex[:12])
    if not question:
        return _error_payload(run_id, conversation_id, question, "The question is empty.", emitter)
    token = _emitter.set(emitter)
    try:
        initial: CopilotState = {
            "run_id": run_id, "conversation_id": conversation_id, "question": question,
            "history": history or [], "trace": [],
        }
        final_state = get_graph().invoke(initial, {"recursion_limit": 30})
        return final_state["payload"]
    except Exception as exc:  # pragma: no cover - defensive path
        return _error_payload(run_id, conversation_id, question, f"{type(exc).__name__}: {str(exc)[:300]}", emitter)
    finally:
        _emitter.reset(token)


def _error_payload(run_id: str, conversation_id: str, question: str, message: str, emitter: EmitFn | None) -> dict[str, Any]:
    lang = "fa" if any("\u0600" <= ch <= "\u06FF" for ch in question) else "en"
    answer = (
        "**خطا در پردازش پرسش**\n\nمتأسفانه پردازش این پرسش با خطا مواجه شد. لطفاً دوباره تلاش کنید."
        if lang == "fa"
        else "**Something went wrong**\n\nI could not complete this request. Please try again."
    )
    payload = {
        "run_id": run_id, "conversation_id": conversation_id, "question": question, "language": lang,
        "intent": None, "focus": None, "status": "error", "route": None, "answer": answer, "method": "error",
        "refusal": None, "period": None, "comparison": None, "query": None, "charts": [], "findings": [],
        "hypotheses": [], "next_steps": [], "scenarios": [],
        "trace": [{"agent": "graph", "step": "error", "status": "error", "title": "Graph execution failed",
                   "detail": message, "duration_ms": 0.0, "meta": {}}],
        "sql": [], "verification": {"status": "not_applicable", "checked": 0, "unverified": [], "notes": []},
        "metrics": {"latency_ms": 0.0, "tokens_in": 0, "tokens_out": 0, "tokens": 0, "cost_usd": 0.0,
                    "llm_calls": 0, "sql_count": 0, "checks_run": 0, "checks_failed": 0, "llm_fallback": False},
        "suggestions": [], "created_at": _now_iso(), "persisted": False, "error": message,
    }
    if emitter is not None:
        try:
            emitter("error", {"message": message, "run_id": run_id})
            emitter("done", payload)
        except Exception:
            pass
    return payload
