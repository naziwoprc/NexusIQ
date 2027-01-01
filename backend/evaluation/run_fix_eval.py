"""Evaluate the two general fixes on a fresh question set (offline or LLM mode).

Fresh questions check:
* offline unclear questions: localized no-match answer, no SQL, no default number;
* hybrid refund questions: both on-time and late counts (and shares) in the answer,
  sourced from the guarded SQL row and the policy chunk.

The holdout set is regression-only and is not read or modified by this script.

Usage (from backend/, with PostgreSQL seeded and optional RAG runtime/model installed):
    python -m evaluation.run_fix_eval                  # offline (no LLM key)
    python -m evaluation.run_fix_eval --mode llm       # uses configured LLM env vars
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.agents.graph import run_copilot
from app.config import settings
from app.rag.runtime import reset_runtime_cache

EVAL_DIR = Path(__file__).resolve().parent
QUESTIONS_PATH = EVAL_DIR / "rag_fix_questions.json"
DEFAULT_OUT = EVAL_DIR / "rag_fix_results.json"
DEFAULT_REPORT = EVAL_DIR / "rag_fix_report.md"
DEFAULT_OUT_LLM = EVAL_DIR / "rag_fix_results_llm.json"
DEFAULT_REPORT_LLM = EVAL_DIR / "rag_fix_report_llm.md"


def _display_path(path: str | Path) -> str:
    resolved = Path(path).resolve()
    try:
        return resolved.relative_to(EVAL_DIR.parent).as_posix()
    except ValueError:
        return resolved.as_posix()


def _short(text: str, limit: int = 120) -> str:
    clean = " ".join((text or "").split())
    return clean if len(clean) <= limit else clean[: limit - 1] + "…"


def _contains_all(answer: str, phrases: list[str], *, ignore_case: bool = True) -> list[str]:
    haystack = answer.lower() if ignore_case else answer
    missing: list[str] = []
    for phrase in phrases:
        needle = phrase.lower() if ignore_case else phrase
        if needle not in haystack:
            missing.append(phrase)
    return missing


def _approx(actual: Any, expected: float) -> bool:
    try:
        return abs(float(actual) - float(expected)) <= 0.011
    except (TypeError, ValueError):
        return False


def _check_unclear(payload: dict[str, Any], expect: dict[str, Any], *, offline: bool) -> list[str]:
    problems: list[str] = []
    answer = str(payload.get("answer") or "")
    if offline:
        if payload.get("status") != "ok":
            problems.append(f"status={payload.get('status')}")
        if payload.get("intent") != expect.get("intent"):
            problems.append(f"intent={payload.get('intent')} expected={expect.get('intent')}")
        if payload.get("method") != "offline":
            problems.append(f"method={payload.get('method')}")
    if payload.get("query") is not None:
        problems.append("query returned")
    if payload.get("sql"):
        problems.append(f"sql_count={len(payload['sql'])}")
    if (payload.get("metrics") or {}).get("sql_count", 0) != 0:
        problems.append(f"metrics.sql_count={(payload.get('metrics') or {}).get('sql_count')}")
    missing = _contains_all(answer, expect.get("phrases") or [])
    if missing:
        problems.append(f"missing phrases={missing}")
    if expect.get("no_default_number") and re.search(r"\d", answer):
        problems.append("answer contains a digit")
    return problems


def _check_hybrid(payload: dict[str, Any], expect: dict[str, Any]) -> list[str]:
    problems: list[str] = []
    answer = str(payload.get("answer") or "")
    if payload.get("status") != "ok":
        problems.append(f"status={payload.get('status')}")
    if payload.get("intent") != expect.get("intent"):
        problems.append(f"intent={payload.get('intent')} expected={expect.get('intent')}")
    if payload.get("focus") != expect.get("focus"):
        problems.append(f"focus={payload.get('focus')} expected={expect.get('focus')}")
    if payload.get("method") != "offline":
        problems.append(f"method={payload.get('method')}")
    verification = payload.get("verification") or {}
    if verification.get("status") != "verified":
        problems.append(f"verification={verification.get('status')}")
    period = (payload.get("period") or {}).get("label")
    if period != expect.get("period_label"):
        problems.append(f"period={period} expected={expect.get('period_label')}")
    sql_entries = payload.get("sql") or []
    sql_text = str(sql_entries[0].get("sql") if sql_entries else "")
    for alias in ("approved_refunds", "within_sla", "late_refunds", "within_sla_pct", "late_pct"):
        if f"AS {alias}" not in sql_text:
            problems.append(f"SQL missing {alias}")
    for key in ("approved", "within", "late"):
        if str(expect[key]) not in answer:
            problems.append(f"answer missing count {key}={expect[key]}")
    for key in ("within_pct", "late_pct"):
        if f"{float(expect[key]):.2f}" not in answer:
            problems.append(f"answer missing pct {key}={expect[key]}")
    missing = _contains_all(answer, expect.get("phrases") or [], ignore_case=False)
    if missing:
        problems.append(f"missing phrases={missing}")
    sources = payload.get("sources") or []
    chunk_ok = any(
        src.get("policy_key") == expect.get("policy_key")
        and src.get("section_id") == expect.get("section")
        and src.get("lang") == expect.get("chunk_lang")
        for src in sources
    )
    if not chunk_ok:
        problems.append("expected policy source chunk missing")
    return problems


def evaluate_question(item: dict[str, Any], *, offline: bool, conversation_prefix: str) -> dict[str, Any]:
    payload = run_copilot(item["question"], conversation_id=f"{conversation_prefix}-{item['id']}")
    kind = item.get("kind")
    scored = True
    note = ""
    if kind == "unclear":
        # Fix 1 is scoped to the offline engine; with an LLM router these questions are
        # routed/answered by the LLM path and are recorded as informational only.
        if offline:
            problems = _check_unclear(payload, item.get("expect") or {}, offline=True)
        else:
            problems = []
            scored = False
            note = "offline-only fix; LLM routing is out of scope for this check"
    elif kind == "hybrid_refund":
        problems = _check_hybrid(payload, item.get("expect") or {})
    else:
        problems = [f"unknown kind={kind!r}"]
    metrics = payload.get("metrics") or {}
    return {
        "id": item["id"],
        "lang": item.get("lang"),
        "kind": kind,
        "question": item["question"],
        "scored": scored,
        "passed": (not problems) if scored else True,
        "problems": problems,
        "note": note,
        "status": payload.get("status"),
        "intent": payload.get("intent"),
        "focus": payload.get("focus"),
        "method": payload.get("method"),
        "query_mode": ((payload.get("query") or {}).get("mode") if payload.get("query") else None),
        "period_label": (payload.get("period") or {}).get("label"),
        "sql_count": metrics.get("sql_count", 0),
        "verification_status": (payload.get("verification") or {}).get("status"),
        "sources": [src.get("chunk_id") for src in (payload.get("sources") or [])],
        "answer_excerpt": _short(payload.get("answer") or "", 260),
        "tokens": metrics.get("tokens", 0),
        "llm_calls": metrics.get("llm_calls", 0),
        "cost_usd": metrics.get("cost_usd", 0.0),
        "latency_ms": metrics.get("latency_ms"),
    }


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    def _group(kind: str) -> dict[str, Any]:
        group = [r for r in rows if r["kind"] == kind]
        scored = [r for r in group if r.get("scored", True)]
        return {
            "total": len(group),
            "scored": len(scored),
            "passed": sum(1 for r in scored if r["passed"]),
        }

    scored_rows = [r for r in rows if r.get("scored", True)]
    latencies = [r["latency_ms"] or 0.0 for r in scored_rows]
    return {
        "total": len(rows),
        "scored": len(scored_rows),
        "passed": sum(1 for r in scored_rows if r["passed"]),
        "failed_ids": [r["id"] for r in scored_rows if not r["passed"]],
        "skipped_ids": [r["id"] for r in rows if not r.get("scored", True)],
        "by_kind": {"unclear": _group("unclear"), "hybrid_refund": _group("hybrid_refund")},
        "usage": {
            "tokens_total": sum(int(r.get("tokens") or 0) for r in rows),
            "llm_calls_total": sum(int(r.get("llm_calls") or 0) for r in rows),
            "cost_usd_total": round(sum(float(r.get("cost_usd") or 0.0) for r in rows), 6),
        },
        "latency_ms": {
            "avg_ms": round(statistics.mean(latencies), 2) if latencies else 0.0,
            "p50_ms": round(statistics.median(latencies), 2) if latencies else 0.0,
            "max_ms": round(max(latencies), 2) if latencies else 0.0,
        },
    }


def render_report(results: dict[str, Any]) -> str:
    meta = results["meta"]
    s = results["summary"]
    rows = results["questions"]
    is_llm = meta.get("mode") == "llm"
    lines = [
        "# Fresh fix evaluation (offline unclear questions + hybrid refund on-time/late)",
        "",
        f"Generated: {meta['generated_at']}",
        "",
        "This is the fresh question set written after the holdout baseline to measure the two general "
        "fixes. The holdout questions are not reused here and remain regression-only.",
        "",
        "## Configuration",
        "",
        f"- Mode: `{meta['mode']}`" + (
            f" (model `{meta.get('llm_model')}`, temperature {meta.get('llm_temperature')})"
            if is_llm else " (deterministic offline engine, no LLM key)"
        ),
        f"- Question set: `{meta['questions_path']}` ({s['total']} fresh questions)",
        "",
        "## Headline counts",
        "",
        "| Group | Passed | Scored | Total |",
        "| --- | ---: | ---: | ---: |",
        f"| Offline unclear questions | {s['by_kind']['unclear']['passed']} | "
        f"{s['by_kind']['unclear']['scored']} | {s['by_kind']['unclear']['total']} |",
        f"| Hybrid refund on-time/late questions | {s['by_kind']['hybrid_refund']['passed']} | "
        f"{s['by_kind']['hybrid_refund']['scored']} | {s['by_kind']['hybrid_refund']['total']} |",
        f"| **All fresh questions** | **{s['passed']}** | **{s['scored']}** | **{s['total']}** |",
        f"| Latency avg / p50 / max | {s['latency_ms']['avg_ms']} / "
        f"{s['latency_ms']['p50_ms']} / {s['latency_ms']['max_ms']} ms |",
    ]
    if s.get("skipped_ids"):
        lines.append(f"| Not scored in this mode | — | — | {', '.join(s['skipped_ids'])} |")
    if is_llm:
        u = s["usage"]
        lines.append(f"| LLM calls / tokens / cost | {u['llm_calls_total']} / {u['tokens_total']} / "
                     f"${u['cost_usd_total']:.6f} |")
    lines.extend([
        "",
        "## Per-question results",
        "",
        "| ID | Lang | Kind | Route | Method | Passed | Problems | Answer excerpt |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ])
    for r in rows:
        route = f"{r['intent']}/{r['focus']}"
        if r.get("scored", True):
            passed_col = "**yes**" if r["passed"] else "**no**"
            problems = "; ".join(r["problems"]) if r["problems"] else "—"
        else:
            passed_col = "n/a"
            problems = r.get("note") or "not scored in this mode"
        lines.append(
            f"| {r['id']} | {r['lang']} | {r['kind']} | `{route}` | {r['method']} | "
            f"{passed_col} | {_short(problems, 80)} | "
            f"{_short(r['answer_excerpt'], 100)} |"
        )
    lines.extend([
        "",
        "## Notes",
        "",
        "- The offline unclear checks require an `analytics` route, no guarded SQL executed, no "
        "default number in the answer, and the localized no-match wording. Fix 1 targets the offline "
        "engine, so these questions are scored only in offline mode; in LLM mode they are recorded "
        "as informational and excluded from the score.",
        "- The hybrid refund checks require route `hybrid/refund_processing_sla`, the expected period, "
        "guarded SQL selecting approved/within-SLA/late counts and shares, a verified answer with both "
        "counts/shares, the localized on-time/late wording (`on time`/`late` or `به‌موقع`/`دیرتر`), "
        "and the cited refund policy chunk.",
        "- This set was not used for tuning: the fixes were implemented before the fresh run and "
        "parameters/thresholds/prompts were not changed on its results.",
        "",
    ])
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Run the fresh fix evaluation")
    parser.add_argument("--questions", default=str(QUESTIONS_PATH))
    parser.add_argument("--out", default=None)
    parser.add_argument("--report", default=None)
    parser.add_argument("--mode", choices=("offline", "llm"), default="offline")
    parser.add_argument("--delay", type=float, default=0.0)
    args = parser.parse_args(argv)

    is_llm = args.mode == "llm"
    if is_llm and not settings.llm_enabled:
        print(
            "error: --mode llm requires an LLM key (LLM_API_KEY / backend .env); "
            "the offline mode does not need one.",
            file=sys.stderr,
        )
        return 2
    out_path = args.out or str(DEFAULT_OUT_LLM if is_llm else DEFAULT_OUT)
    report_path = args.report or str(DEFAULT_REPORT_LLM if is_llm else DEFAULT_REPORT)

    doc = json.loads(Path(args.questions).read_text(encoding="utf-8"))
    items = doc["questions"]
    original_key = settings.llm_api_key
    if not is_llm:
        settings.llm_api_key = None
    reset_runtime_cache()
    rows: list[dict[str, Any]] = []
    try:
        prefix = "fix-eval-llm" if is_llm else "fix-eval"
        for idx, item in enumerate(items):
            row = evaluate_question(item, offline=not is_llm, conversation_prefix=prefix)
            rows.append(row)
            print(
                f"[{row['id']:>3}] {'PASS' if row['passed'] else 'FAIL'} "
                f"route={row['intent']}/{row['focus']} method={row['method']} "
                f"sql={row['sql_count']} {row['question'][:56]}",
                flush=True,
            )
            if row["problems"]:
                print(f"      problems: {'; '.join(row['problems'])}", flush=True)
            if args.delay and idx < len(items) - 1:
                time.sleep(args.delay)
    finally:
        settings.llm_api_key = original_key
        reset_runtime_cache()

    summary = summarize(rows)
    meta = {
        "suite": doc.get("name"),
        "suite_version": doc.get("version"),
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "questions_path": _display_path(args.questions),
        "mode": "llm" if is_llm else "offline",
        "llm_enabled": bool(is_llm),
        "llm_model": settings.llm_model if is_llm else None,
        "llm_temperature": settings.llm_temperature if is_llm else None,
        "questions": len(items),
        "holdout_used_for_tuning": False,
    }
    results = {"meta": meta, "summary": summary, "questions": rows}
    Path(out_path).write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    Path(report_path).write_text(render_report(results), encoding="utf-8")

    print(f"\n==== FRESH FIX EVALUATION SUMMARY ({'llm' if is_llm else 'offline'}) ====")
    print(
        f"scored={summary['passed']}/{summary['scored']} failed={summary['failed_ids']} | "
        f"unclear={summary['by_kind']['unclear']['passed']}/{summary['by_kind']['unclear']['scored']} | "
        f"hybrid_refund={summary['by_kind']['hybrid_refund']['passed']}/{summary['by_kind']['hybrid_refund']['scored']}"
        + (f" | skipped={summary['skipped_ids']}" if summary.get("skipped_ids") else "")
    )
    if is_llm:
        u = summary["usage"]
        print(f"llm_calls={u['llm_calls_total']} tokens={u['tokens_total']} cost=${u['cost_usd_total']:.6f}")
    print(f"\nresults -> {out_path}")
    print(f"report  -> {report_path}")
    return 0 if summary["failed_ids"] == [] else 1


if __name__ == "__main__":
    raise SystemExit(main())
