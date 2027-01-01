"""LangGraph orchestration for NexusIQ's copilot.

    START -> route --+--> refuse ----------------------------------------+--> verify -> finalize -> END
                     +--> analytics -------------------------------------+
                     +--> investigate -> synthesize --------------------+
                     +--> retrieve --+--> policy_answer ----------------+
                                     +--> hybrid_plan -> hybrid_answer -+

Every path goes through the verifier and the finalize node (which persists the run).
Nodes only reach the warehouse through the guarded SQL tool (`execute_sql`).
Policy retrieval is lazy: E5 is loaded only for policy questions, and if the optional
runtime or model is missing the policy path degrades to a conservative abstention while
analytics, investigation and the two fixed hybrid templates keep working.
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
from app.agents.findings import build_findings, localize_label
from app.agents.hybrid import hybrid_answer, hybrid_error_answer, plan_hybrid
from app.agents.investigator import InvestigationError, run_investigation
from app.agents.llm import UsageTracker
from app.agents.policy import (
    POLICY_SUGGESTIONS,
    answer_policy,
    answer_policy_offline,
    excerpt_from_chunk,
    excerpts_from_hits,
    not_found_answer,
    unavailable_answer,
)
from app.agents.refusals import refusal_bundle
from app.agents.router import RouteDecision, route_question
from app.agents.synthesizer import offline_answer, synthesize
from app.agents.verifier import (
    strip_sources_section,
    verify_answer,
    verify_hybrid_answer,
    verify_policy_answer,
    verify_sources,
)
from app.config import settings
from app.rag.embeddings import MODEL_NAME, MODEL_REVISION, EmbeddingUnavailableError
from app.rag.policy_rules import (
    FREE_SHIPPING_THRESHOLD_USD,
    HYBRID_POLICY_TARGETS,
    MIN_CHUNK_SCORE,
    REFUND_PROCESSING_SLA_HOURS,
    TOP_K,
)
from app.rag.runtime import find_policy_chunk, retrieve_policy
from app.sqlguard.executor import execute_sql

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
    sources: list[dict[str, Any]]
    retrieval: dict[str, Any] | None
    policy: dict[str, Any] | None
    policy_excerpts: list[dict[str, Any]]
    hybrid: dict[str, Any] | None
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
            "router", "intent", status, f"Intent: {decision.intent}" + (f" · focus: {decision.focus}" if decision.focus != "none" else ""),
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


def _hit_summary(ex: dict[str, Any]) -> dict[str, Any]:
    return {
        "index": ex["index"], "rank": ex["rank"], "chunk_id": ex["chunk_id"],
        "policy_key": ex["policy_key"], "section_id": ex["section_id"], "lang": ex["lang"],
        "score": ex["score"], "confidence": ex["confidence"],
    }


def retrieve_node(state: CopilotState) -> dict[str, Any]:
    """Retrieve numbered policy excerpts for policy answers, or the rule chunk for hybrids."""
    t0 = time.perf_counter()
    intent = state.get("intent")
    question = state["question"]
    language = state.get("language", "en")
    trace: list[dict[str, Any]] = []

    if intent == "hybrid":
        template = state.get("focus") or ""
        target = HYBRID_POLICY_TARGETS.get(template)
        chunk = (
            find_policy_chunk(target["policy_key"], target["section_id"], lang=language)
            if target
            else None
        )
        if chunk is None:
            retrieval = {
                "status": "unavailable", "method": "policy_metadata", "query": question,
                "k": 1, "hits": [], "returned": 0, "min_chunk_score": MIN_CHUNK_SCORE,
                "error": f"policy chunk not found for hybrid template {template!r}",
            }
            trace.append(_step(
                "retriever", "policy_retrieval", "error", "Hybrid policy rule chunk not found",
                str(retrieval["error"]), (time.perf_counter() - t0) * 1000,
                method="policy_metadata", hybrid_template=template,
            ))
            return {"retrieval": retrieval, "policy_excerpts": [], "trace": trace}
        excerpt = excerpt_from_chunk(chunk, index=1)
        retrieval = {
            "status": "ok", "method": "policy_metadata", "query": question, "k": 1,
            "hits": [_hit_summary(excerpt)], "returned": 1,
            "min_chunk_score": MIN_CHUNK_SCORE, "hybrid_template": template,
            "note": "Closed hybrid template cites its policy section by metadata lookup (no embedding model needed).",
        }
        trace.append(_step(
            "retriever", "policy_retrieval", "ok", "Hybrid policy rule matched from corpus metadata",
            f"chunk={excerpt['chunk_id']} · section={excerpt['section_title']}",
            (time.perf_counter() - t0) * 1000,
            method="policy_metadata", hybrid_template=template, chunk_id=excerpt["chunk_id"],
        ))
        return {"retrieval": retrieval, "policy_excerpts": [excerpt], "trace": trace}

    # Policy question: E5 dense retrieval over all policy chunks (lazy-loaded).
    try:
        result = retrieve_policy(question, k=TOP_K)
        excerpts = excerpts_from_hits(result)
        status = "ok" if excerpts else "no_relevant_chunks"
        retrieval = {
            "status": status, "method": "embedding", "model": MODEL_NAME,
            "revision": MODEL_REVISION, "query": question, "k": TOP_K,
            "raw_hits": len(result.hits), "returned": len(excerpts),
            "min_chunk_score": MIN_CHUNK_SCORE,
            "hits": [_hit_summary(ex) for ex in excerpts],
        }
        if excerpts:
            detail = (
                f"{len(excerpts)} relevant of {len(result.hits)} retrieved chunk(s); "
                f"top={excerpts[0]['chunk_id']} (score {excerpts[0]['confidence']:.3f})."
            )
            title = "Policy excerpts retrieved with the local multilingual embedding model"
        else:
            detail = (
                f"All {len(result.hits)} retrieved chunk(s) were below the clearly-unrelated "
                f"cutoff ({MIN_CHUNK_SCORE}); the policy agent will abstain."
            )
            title = "No policy chunk passed the clearly-unrelated score cutoff"
        trace.append(_step(
            "retriever", "policy_retrieval", "ok" if excerpts else "abstain", title, detail,
            (time.perf_counter() - t0) * 1000, method="embedding", model=MODEL_NAME,
            returned=len(excerpts), raw_hits=len(result.hits),
            hits=[ex["chunk_id"] for ex in excerpts],
        ))
        return {"retrieval": retrieval, "policy_excerpts": excerpts, "trace": trace}
    except EmbeddingUnavailableError as exc:
        retrieval = {
            "status": "unavailable", "method": "embedding", "model": MODEL_NAME,
            "revision": MODEL_REVISION, "query": question, "k": TOP_K, "hits": [],
            "returned": 0, "min_chunk_score": MIN_CHUNK_SCORE, "error": str(exc)[:300],
        }
        trace.append(_step(
            "retriever", "policy_retrieval", "unavailable", "Policy retrieval unavailable",
            "The optional embedding runtime/model is not installed; the policy path abstains conservatively.",
            (time.perf_counter() - t0) * 1000, method="embedding", error=str(exc)[:200],
        ))
        return {"retrieval": retrieval, "policy_excerpts": [], "trace": trace}
    except Exception as exc:  # pragma: no cover - defensive retrieval failure path
        retrieval = {
            "status": "error", "method": "embedding", "model": MODEL_NAME,
            "revision": MODEL_REVISION, "query": question, "k": TOP_K, "hits": [],
            "returned": 0, "min_chunk_score": MIN_CHUNK_SCORE,
            "error": f"{type(exc).__name__}: {str(exc)[:300]}",
        }
        trace.append(_step(
            "retriever", "policy_retrieval", "error", "Policy retrieval failed",
            str(retrieval["error"])[:300], (time.perf_counter() - t0) * 1000, method="embedding",
        ))
        return {"retrieval": retrieval, "policy_excerpts": [], "trace": trace}


def policy_answer_node(state: CopilotState) -> dict[str, Any]:
    """Answer a policy question from the retrieved excerpts (answerability first in LLM mode)."""
    t0 = time.perf_counter()
    usage: UsageTracker = state["usage"]
    language = state.get("language", "en")
    retrieval = state.get("retrieval") or {}
    excerpts = state.get("policy_excerpts") or []
    suggestions = list(POLICY_SUGGESTIONS.get("fa" if language == "fa" else "en", POLICY_SUGGESTIONS["en"]))

    if retrieval.get("status") in ("unavailable", "error"):
        answer = unavailable_answer(language)
        bundle: dict[str, Any] = {
            "answer": answer, "body": answer, "sources": [], "answerable": False,
            "used_chunks": [], "method": "offline", "reason": "retrieval_unavailable",
            "llm_fallback": False,
        }
        trace = [_step(
            "policy", "answer", "unavailable", "Policy question abstained: retrieval unavailable",
            str(retrieval.get("error") or "embedding runtime unavailable")[:300],
            (time.perf_counter() - t0) * 1000, answerable=False, reason="retrieval_unavailable",
        )]
        return {
            "policy": bundle, "answer": answer, "sources": [], "method": "offline",
            "suggestions": suggestions, "next_steps": [], "charts": [], "findings": [],
            "hypotheses": [], "scenarios": [], "query": None, "sql": [], "trace": trace,
        }

    bundle = answer_policy(state["question"], language, excerpts, usage)
    answerable = bool(bundle.get("answerable"))
    title = (
        "Policy answer grounded in cited excerpts"
        if answerable
        else "Policy question abstained: no grounded answer found in the excerpts"
    )
    detail = (
        f"method={bundle['method']} · sources={len(bundle.get('sources') or [])}"
        + (f" · coverage={bundle.get('coverage')}" if bundle.get("coverage") is not None else "")
        + (f" · fallback={bundle.get('fallback_reason')}" if bundle.get("fallback_reason") else "")
    )
    trace = [_step(
        "policy", "answer", "ok" if answerable else "abstained", title, detail,
        (time.perf_counter() - t0) * 1000, method=bundle["method"], answerable=answerable,
        reason=bundle.get("reason"), sources=[s["chunk_id"] for s in (bundle.get("sources") or [])],
        coverage=bundle.get("coverage"), matched_tokens=bundle.get("matched_tokens"),
        llm_fallback=bool(bundle.get("llm_fallback")),
    )]
    return {
        "policy": bundle, "answer": bundle["answer"], "sources": bundle.get("sources") or [],
        "method": bundle["method"], "suggestions": suggestions, "next_steps": [],
        "charts": [], "findings": [], "hypotheses": [], "scenarios": [], "query": None,
        "sql": [], "trace": trace, "llm_fallback": bool(bundle.get("llm_fallback")),
    }


def hybrid_plan_node(state: CopilotState) -> dict[str, Any]:
    """Build and execute the fixed guarded SQL template for a supported hybrid question."""
    t0 = time.perf_counter()
    template = state.get("focus") or ""
    language = state.get("language", "en")
    question = state["question"]
    try:
        plan = plan_hybrid(template, question, language)
    except Exception as exc:
        error = f"{type(exc).__name__}: {str(exc)[:300]}"
        hybrid = {"ok": False, "template": template, "error": error, "sql": "", "rows": []}
        trace = [_step(
            "hybrid", "plan", "error", "Hybrid plan failed", error,
            (time.perf_counter() - t0) * 1000, template=template,
        )]
        return {"hybrid": hybrid, "query": None, "sql": [], "trace": trace}

    sql = plan["sql"]
    sql_id = f"hybrid_{template}"
    try:
        result = execute_sql(sql, sql_id=sql_id)
        entry = {
            "id": sql_id, "title": plan["title"], "sql": sql, "ok": True,
            "duration_ms": result.duration_ms, "rows": result.row_count, "source": "hybrid",
        }
        emit("sql", {"id": sql_id, "title": plan["title"], "sql": sql, "ok": True,
                     "source": "hybrid", "rows": result.row_count})
        hybrid = {
            "ok": True, "template": template, "plan": plan, "sql": sql,
            "columns": result.columns, "rows": result.rows, "row_count": result.row_count,
            "duration_ms": result.duration_ms, "error": None,
        }
        trace = [_step(
            "hybrid", "sql", "ok", plan["title"],
            f"Fixed guarded SQL template on the read-only role; {result.row_count} row(s) returned; "
            f"period={plan['period']['label']}.",
            (time.perf_counter() - t0) * 1000, template=template, period=plan["period"]["label"],
            query_ms=result.duration_ms, guard_tables=(result.guard or {}).get("tables", []),
        )]
        return {"hybrid": hybrid, "query": None, "sql": [entry], "trace": trace}
    except Exception as exc:
        error = f"{type(exc).__name__}: {str(exc)[:300]}"
        entry = {
            "id": sql_id, "title": plan["title"], "sql": sql, "ok": False,
            "duration_ms": 0.0, "rows": 0, "source": "hybrid", "error": error,
        }
        emit("sql", {"id": sql_id, "title": plan["title"], "sql": sql, "ok": False,
                     "source": "hybrid", "rows": 0})
        hybrid = {"ok": False, "template": template, "plan": plan, "sql": sql, "rows": [], "error": error}
        trace = [_step(
            "hybrid", "sql", "error", "Hybrid SQL failed", error,
            (time.perf_counter() - t0) * 1000, template=template,
        )]
        return {"hybrid": hybrid, "query": None, "sql": [entry], "trace": trace}


def hybrid_answer_node(state: CopilotState) -> dict[str, Any]:
    """Build the deterministic citation-bearing answer from the SQL row and policy rule."""
    t0 = time.perf_counter()
    language = state.get("language", "en")
    question = state["question"]
    hybrid = state.get("hybrid") or {}
    suggestions = list(POLICY_SUGGESTIONS.get("fa" if language == "fa" else "en", POLICY_SUGGESTIONS["en"]))
    plan = hybrid.get("plan") or {}
    target = plan.get("policy_target") or {}
    chunk = (
        find_policy_chunk(target["policy_key"], target["section_id"], lang=language)
        if target
        else None
    )
    if not hybrid.get("ok") or chunk is None:
        answer = hybrid_error_answer(language)
        detail = str(hybrid.get("error") or "policy chunk missing for hybrid template")[:300]
        trace = [_step(
            "hybrid", "answer", "error", "Hybrid answer unavailable", detail,
            (time.perf_counter() - t0) * 1000, template=hybrid.get("template"),
        )]
        return {
            "answer": answer, "sources": [], "method": "offline", "suggestions": suggestions,
            "next_steps": [], "charts": [], "findings": [], "hypotheses": [], "scenarios": [],
            "hybrid": {**hybrid, "answerable": False}, "trace": trace,
        }
    out = hybrid_answer(
        hybrid["template"], language, plan, hybrid.get("rows") or [], chunk, question,
    )
    hybrid = {
        **hybrid, "answerable": True, "body": out["body"], "sources": out["sources"],
        "excerpt": out["excerpt"], "period": out["period"],
    }
    trace = [_step(
        "hybrid", "answer", "ok", "Hybrid answer drafted from the guarded SQL row and policy rule",
        f"template={hybrid['template']} · period={out['period']['label']} · sources={len(out['sources'])}",
        (time.perf_counter() - t0) * 1000, template=hybrid["template"],
        sources=[s["chunk_id"] for s in out["sources"]],
    )]
    return {
        "hybrid": hybrid, "answer": out["answer"], "sources": out["sources"],
        "method": out["method"], "suggestions": suggestions, "next_steps": [],
        "charts": [], "findings": [], "hypotheses": [], "scenarios": [], "trace": trace,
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

    if intent == "policy":
        bundle = state.get("policy") or {}
        language = state.get("language", "en")
        if not bundle.get("answerable"):
            reason = bundle.get("reason") or "no_grounded_answer"
            verification = {
                **verification,
                "notes": [
                    "Policy question abstained: no grounded answer was found in the retrieved excerpts, "
                    "so there is nothing to source-check.",
                ],
                "answerable": False, "abstain_reason": reason,
            }
            trace.append(_step(
                "verifier", "citations", "skipped", "Verification not applicable: policy answer abstained",
                f"Abstain reason: {reason}", 0.0,
            ))
            emit("answer", {"answer": state.get("answer", ""), "method": state.get("method", "offline")})
            return {"verification": verification, "trace": trace}

        excerpts = state.get("policy_excerpts") or []
        body = bundle.get("body") or strip_sources_section(state.get("answer", ""))
        res = verify_policy_answer(body, excerpts)
        src_res = verify_sources(bundle.get("sources") or [], excerpts)
        if res["status"] == "verified" and src_res["status"] == "verified":
            method = state.get("method", "offline")
            verification = {
                **res,
                "status": "verified",
                "source": "llm" if method == "llm" else ("offline_fallback" if method == "offline_fallback" else "offline"),
                "sources_checked": src_res["checked"],
                "notes": [
                    f"Source check: {len(res['cited_indices'])} citation(s) and {res['checked']} figure(s) "
                    "were traced to the cited policy excerpts; source quotes are exact substrings of the chunks.",
                    "Source check only: answerability was judged separately by the policy agent before answering.",
                ],
                "answerable": True,
            }
            trace.append(_step(
                "verifier", "citations", "ok",
                f"Source check: {len(res['cited_indices'])} citation(s) and {res['checked']} figure(s) traced to policy excerpts",
                "Citations point at retrieved chunks; every quoted source is an exact substring of its chunk. "
                "This checks provenance, not whether the excerpt answers the question.",
                (time.perf_counter() - t0) * 1000, cited_chunk_ids=res["cited_chunk_ids"],
            ))
            emit("answer", {"answer": state.get("answer", ""), "method": method})
            return {"verification": verification, "trace": trace}

        # LLM draft failed the citation/source check: fall back to the conservative extractor.
        fallback = answer_policy_offline(state["question"], language, excerpts)
        problems: list[str] = list(res.get("unverified") or [])
        problems += [f"invalid citation [{idx}]" for idx in res.get("invalid_citations") or []]
        if res.get("missing_citations"):
            problems.append("missing citations")
        problems += list(src_res.get("quote_mismatches") or [])
        if fallback.get("answerable"):
            fb = verify_policy_answer(fallback["body"], excerpts)
            fb_src = verify_sources(fallback.get("sources") or [], excerpts)
            if fb["status"] == "verified" and fb_src["status"] == "verified":
                verification = {
                    **fb,
                    "status": "verified",
                    "source": "offline_fallback",
                    "sources_checked": fb_src["checked"],
                    "notes": [
                        "Policy draft failed the citation/source check: " + "; ".join(str(p) for p in problems[:6]),
                        "Replaced by the conservative extractive answer built from the cited excerpt.",
                    ],
                    "answerable": True,
                }
                trace.append(_step(
                    "verifier", "citations", "fallback",
                    "Policy draft rejected by the citation/source check; conservative fallback used",
                    "; ".join(str(p) for p in problems[:6]), (time.perf_counter() - t0) * 1000,
                ))
                bundle = {
                    **bundle, "body": fallback["body"], "sources": fallback["sources"],
                    "used_chunks": fallback.get("used_chunks") or [], "method": "offline_fallback",
                    "reason": fallback.get("reason"), "coverage": fallback.get("coverage"),
                    "matched_tokens": fallback.get("matched_tokens"),
                }
                emit("answer", {"answer": fallback["answer"], "method": "offline_fallback"})
                return {
                    "answer": fallback["answer"], "sources": fallback["sources"],
                    "method": "offline_fallback", "llm_fallback": True, "policy": bundle,
                    "verification": verification, "trace": trace,
                }

        answer = not_found_answer(language)
        verification = {
            **verification,
            "status": "not_applicable",
            "source": "offline_fallback",
            "notes": [
                "Policy draft failed the citation/source check: " + "; ".join(str(p) for p in problems[:6]),
                "The conservative offline fallback found no grounded answer; abstained.",
            ],
            "answerable": False, "abstain_reason": "draft_rejected_and_offline_guard_abstained",
        }
        trace.append(_step(
            "verifier", "citations", "fallback",
            "Policy draft rejected by the citation/source check; conservative fallback abstained",
            "; ".join(str(p) for p in problems[:6]), (time.perf_counter() - t0) * 1000,
        ))
        bundle = {
            **bundle, "answer": answer, "body": answer, "sources": [], "answerable": False,
            "used_chunks": [], "method": "offline_fallback", "reason": "draft_rejected_abstained",
        }
        emit("answer", {"answer": answer, "method": "offline_fallback"})
        return {
            "answer": answer, "sources": [], "method": "offline_fallback", "llm_fallback": True,
            "policy": bundle, "verification": verification, "trace": trace,
        }

    if intent == "hybrid":
        hybrid = state.get("hybrid") or {}
        if not hybrid.get("ok") or not hybrid.get("answerable"):
            verification = {
                **verification,
                "notes": ["Hybrid answer could not be produced; nothing to source-check."],
            }
            trace.append(_step(
                "verifier", "citations", "skipped",
                "Verification not applicable: hybrid answer unavailable", "", 0.0,
            ))
            emit("answer", {"answer": state.get("answer", ""), "method": state.get("method", "offline")})
            return {"verification": verification, "trace": trace}

        excerpt = hybrid.get("excerpt") or {}
        period = hybrid.get("period") or {}
        period_label = str(period.get("label") or "")
        res = verify_hybrid_answer(
            state.get("answer", ""), hybrid.get("rows") or [], excerpt,
            extra_texts=[
                period_label, localize_label(period_label, fa=True),
                str(FREE_SHIPPING_THRESHOLD_USD), str(REFUND_PROCESSING_SLA_HOURS),
            ],
            sources=state.get("sources") or [],
        )
        if res["status"] == "verified":
            verification = {
                **res,
                "status": "verified",
                "source": "hybrid",
                "notes": [
                    f"Source check: {res['checked']} figure(s) traced to the guarded SQL result or the cited policy excerpt.",
                    "Hybrid template used a fixed guarded query and cited the matching policy section; source check only.",
                ],
            }
            trace.append(_step(
                "verifier", "citations", "ok",
                f"Source check: {res['checked']} figure(s) traced to the SQL row and policy excerpt",
                "Every number in the hybrid answer appears in the guarded query result or the cited policy rule.",
                (time.perf_counter() - t0) * 1000, cited_chunk_ids=res.get("cited_chunk_ids", []),
            ))
            emit("answer", {"answer": state.get("answer", ""), "method": state.get("method", "offline")})
            return {"verification": verification, "trace": trace}

        verification = {
            **res,
            "status": "needs_review",
            "source": "hybrid",
            "notes": [
                "Hybrid answer had figures/citations not traceable to the SQL row or cited policy excerpt; review.",
            ],
        }
        trace.append(_step(
            "verifier", "citations", "warning",
            "Hybrid answer has uncited or unsourced content",
            "Unverified: " + ", ".join(res.get("unverified") or []),
            (time.perf_counter() - t0) * 1000,
        ))
        emit("answer", {"answer": state.get("answer", ""), "method": state.get("method", "offline")})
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
    duration_ms = round(sum(float(t.get("duration_ms") or 0.0) for t in trace if t.get("agent") in ("router", "analytics", "investigator", "synthesizer", "verifier", "refusal", "retriever", "policy", "hybrid")), 2)
    query = state.get("query")
    inv = state.get("investigation")
    period = None
    comparison = None
    if query:
        period, comparison = query.get("period"), query.get("comparison")
    elif inv:
        period, comparison = inv["period"], inv["previous"]
    elif state.get("hybrid"):
        period = (state.get("hybrid") or {}).get("period")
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
        "sources": state.get("sources") or [],
        "retrieval": state.get("retrieval"),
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
    if intent in ("policy", "hybrid"):
        return "retrieve"
    return "analytics"


def _after_retrieve(state: CopilotState) -> str:
    return "hybrid_plan" if state.get("intent") == "hybrid" else "policy_answer"


def build_graph():
    g = StateGraph(CopilotState)
    g.add_node("route", route_node)
    g.add_node("refuse", refuse_node)
    g.add_node("analytics", analytics_node)
    g.add_node("investigate", investigate_node)
    g.add_node("synthesize", synthesizer_node)
    g.add_node("retrieve", retrieve_node)
    g.add_node("policy_answer", policy_answer_node)
    g.add_node("hybrid_plan", hybrid_plan_node)
    g.add_node("hybrid_answer", hybrid_answer_node)
    g.add_node("verify", verify_node)
    g.add_node("finalize", finalize_node)
    g.add_edge(START, "route")
    g.add_conditional_edges(
        "route", _after_route,
        {"refuse": "refuse", "analytics": "analytics", "investigate": "investigate", "retrieve": "retrieve"},
    )
    g.add_conditional_edges(
        "retrieve", _after_retrieve,
        {"policy_answer": "policy_answer", "hybrid_plan": "hybrid_plan"},
    )
    g.add_edge("refuse", "verify")
    g.add_edge("analytics", "verify")
    g.add_edge("investigate", "synthesize")
    g.add_edge("synthesize", "verify")
    g.add_edge("policy_answer", "verify")
    g.add_edge("hybrid_plan", "hybrid_answer")
    g.add_edge("hybrid_answer", "verify")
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
        "sql": [], "sources": [], "retrieval": None,
        "verification": {"status": "not_applicable", "checked": 0, "unverified": [], "notes": []},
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
