"""Evaluate the policy/hybrid answer path on the dev set (offline or LLM mode).

This is deliberately separate from ``run_rag_retrieval_eval.py``:
* retrieval eval compares retrieval methods and ranking metrics;
* this answer eval runs the full LangGraph policy/hybrid answer path and reports
  answerability outcomes, especially the two failure directions: answerable questions
  rejected (false abstentions) and unanswerable questions answered (false answers).
  In LLM mode it also reports how often the LLM path fell back to the offline path.

The dev set is the only tuning set. The user-supplied holdout must not be read here.

Usage (from backend/, with PostgreSQL seeded and optional RAG runtime/model installed):
    python -m evaluation.run_rag_answer_eval                 # offline (no LLM key)
    python -m evaluation.run_rag_answer_eval --mode llm      # uses configured LLM env vars
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.agents.graph import run_copilot
from app.config import settings
from app.rag.embeddings import MODEL_DIM, MODEL_NAME, MODEL_REVISION, PASSAGE_PREFIX, QUERY_PREFIX
from app.rag.policy_rules import TOP_K
from app.rag.runtime import reset_runtime_cache

EVAL_DIR = Path(__file__).resolve().parent
DEV_QUESTIONS_PATH = EVAL_DIR / "rag_dev_questions.json"
DEFAULT_OUT = EVAL_DIR / "rag_answer_results.json"
DEFAULT_REPORT = EVAL_DIR / "rag_answer_report.md"
DEFAULT_OUT_LLM = EVAL_DIR / "rag_answer_results_llm.json"
DEFAULT_REPORT_LLM = EVAL_DIR / "rag_answer_report_llm.md"


def _display_path(path: str | Path) -> str:
    """Backend-relative POSIX path for reports, so artifacts contain no machine paths."""
    resolved = Path(path).resolve()
    try:
        return resolved.relative_to(EVAL_DIR.parent).as_posix()
    except ValueError:
        return resolved.as_posix()


def _short(text: str, limit: int = 72) -> str:
    clean = " ".join((text or "").split())
    return clean if len(clean) <= limit else clean[: limit - 1] + "…"


def _source_matches(sources: list[dict[str, Any]], expected: dict[str, Any] | None) -> bool:
    if not expected:
        return False
    return any(
        src.get("policy_key") == expected.get("policy_key")
        and src.get("section_id") == expected.get("section")
        for src in sources
    )


def evaluate_question(item: dict[str, Any], conversation_prefix: str = "rag-answer-eval") -> dict[str, Any]:
    payload = run_copilot(item["question"], conversation_id=f"{conversation_prefix}-{item['id']}")
    verification = payload.get("verification") or {}
    sources = payload.get("sources") or []
    retrieval = payload.get("retrieval") or {}
    intent = payload.get("intent")
    expected_intent = "hybrid" if item.get("type") == "hybrid" else "policy"

    # Answered = the graph returned a grounded policy/hybrid answer with source citations
    # that passed the source check. Abstentions have no sources and an abstain reason.
    answered = bool(sources) and verification.get("status") == "verified"
    source_match = _source_matches(sources, item.get("expected"))
    answerable = not bool(item.get("unanswerable"))
    route_ok = intent == expected_intent
    if item.get("type") == "hybrid":
        route_ok = route_ok and payload.get("focus") in (
            "free_shipping_threshold",
            "refund_processing_sla",
        )

    trace_meta: dict[str, Any] = {}
    fallback_detail = ""
    for step in payload.get("trace") or []:
        if step.get("agent") == "policy" and step.get("step") == "answer" and not trace_meta:
            trace_meta = step.get("meta") or {}
        if step.get("agent") == "verifier" and step.get("step") == "citations" and step.get("status") == "fallback":
            fallback_detail = str(step.get("detail") or "")

    method = payload.get("method")
    metrics = payload.get("metrics") or {}
    llm_fallback = bool(metrics.get("llm_fallback")) or method == "offline_fallback"
    fallback_reason = ""
    if llm_fallback:
        fallback_reason = fallback_detail or str(trace_meta.get("reason") or "")

    abstain_reason = verification.get("abstain_reason")
    if not abstain_reason and not answered:
        abstain_reason = (
            trace_meta.get("reason")
            or (retrieval.get("error") if retrieval.get("status") == "unavailable" else None)
            or retrieval.get("status")
        )

    return {
        "id": item["id"],
        "lang": item["lang"],
        "type": item.get("type"),
        "question": item["question"],
        "answerable": answerable,
        "expected": item.get("expected"),
        "intent": intent,
        "focus": payload.get("focus"),
        "route_ok": route_ok,
        "answered": answered,
        "sources": [src.get("chunk_id") for src in sources],
        "source_match": source_match if answerable else None,
        "verification_status": verification.get("status"),
        "verification_checked": verification.get("checked"),
        "verification_unverified": verification.get("unverified", []),
        "abstain_reason": abstain_reason,
        "retrieval_status": retrieval.get("status"),
        "retrieval_method": retrieval.get("method"),
        "coverage": trace_meta.get("coverage"),
        "matched_tokens": trace_meta.get("matched_tokens"),
        "method": method,
        "llm_fallback": llm_fallback,
        "fallback_reason": fallback_reason,
        "tokens": metrics.get("tokens", 0),
        "llm_calls": metrics.get("llm_calls", 0),
        "cost_usd": metrics.get("cost_usd", 0.0),
        "metrics_latency_ms": metrics.get("latency_ms"),
        "answer_excerpt": _short(payload.get("answer", ""), 220),
    }


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    answerable = [r for r in rows if r["answerable"]]
    unanswerable = [r for r in rows if not r["answerable"]]
    rejected = [r for r in answerable if not r["answered"]]
    false_answers = [r for r in unanswerable if r["answered"]]
    source_misses = [r for r in answerable if r["answered"] and not r["source_match"]]

    def _by(kind: str) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for value in sorted({r[kind] for r in rows}):
            group = [r for r in rows if r[kind] == value]
            ans = [r for r in group if r["answerable"]]
            unans = [r for r in group if not r["answerable"]]
            out[str(value)] = {
                "total": len(group),
                "answerable": len(ans),
                "answerable_answered": sum(1 for r in ans if r["answered"]),
                "answerable_rejected": sum(1 for r in ans if not r["answered"]),
                "unanswerable": len(unans),
                "unanswerable_answered": sum(1 for r in unans if r["answered"]),
                "unanswerable_abstained": sum(1 for r in unans if not r["answered"]),
            }
        return out

    latencies = [r["metrics_latency_ms"] or 0.0 for r in rows]
    fallbacks = [r for r in rows if r.get("llm_fallback")]
    method_counts: dict[str, int] = {}
    for r in rows:
        key = str(r.get("method") or "unknown")
        method_counts[key] = method_counts.get(key, 0) + 1
    return {
        "total": len(rows),
        "answerable_total": len(answerable),
        "answerable_answered": sum(1 for r in answerable if r["answered"]),
        "answerable_rejected": len(rejected),
        "answerable_rejected_ids": [r["id"] for r in rejected],
        "answerable_source_matches": sum(1 for r in answerable if r["source_match"]),
        "answerable_source_misses": [r["id"] for r in source_misses],
        "unanswerable_total": len(unanswerable),
        "unanswerable_abstained": sum(1 for r in unanswerable if not r["answered"]),
        "unanswerable_answered": len(false_answers),
        "unanswerable_answered_ids": [r["id"] for r in false_answers],
        "route_mismatches": [r["id"] for r in rows if not r["route_ok"]],
        "verification_failures": [
            r["id"]
            for r in rows
            if r["answered"] and r["verification_status"] != "verified"
        ],
        "method_counts": method_counts,
        "llm_fallbacks": {
            "total": len(fallbacks),
            "ids": [r["id"] for r in fallbacks],
            "answered": sum(1 for r in fallbacks if r["answered"]),
            "abstained": sum(1 for r in fallbacks if not r["answered"]),
            "answerable_fallbacks": sum(1 for r in fallbacks if r["answerable"]),
            "unanswerable_fallbacks": sum(1 for r in fallbacks if not r["answerable"]),
            "details": [
                {
                    "id": r["id"],
                    "answerable": r["answerable"],
                    "answered": r["answered"],
                    "answer_excerpt": r["answer_excerpt"],
                    "fallback_reason": r["fallback_reason"],
                }
                for r in fallbacks
            ],
        },
        "usage": {
            "tokens_total": sum(int(r.get("tokens") or 0) for r in rows),
            "llm_calls_total": sum(int(r.get("llm_calls") or 0) for r in rows),
            "cost_usd_total": round(sum(float(r.get("cost_usd") or 0.0) for r in rows), 6),
        },
        "by_type": _by("type"),
        "by_lang": _by("lang"),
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
    if is_llm:
        intro = (
            "This report evaluates the **answer path** (retrieval -> policy/hybrid answer -> source "
            f"check) on the 20-question dev set in LLM mode (`{meta.get('llm_model')}`; answerability "
            "first, then source check, with conservative offline fallback)."
        )
        mode_line = (
            f"- Mode: `llm` (model `{meta.get('llm_model')}`, temperature "
            f"{meta.get('llm_temperature')}); policy answers are answerable-first and source-checked, "
            "rejected drafts fall back to the conservative offline extractor"
        )
    else:
        intro = (
            "This report evaluates the **answer path** (retrieval -> policy/hybrid answer -> source "
            "check) on the 20-question dev set in offline mode (no LLM key)."
        )
        mode_line = "- Mode: `offline` (deterministic offline engine; no LLM key, 0 tokens)"
    lines = [
        "# Policy RAG answer evaluation (dev)",
        "",
        f"Generated: {meta['generated_at']}",
        "",
        intro + " It is separate from `rag_retrieval_report.md`, which compares retrievers. "
        "The user-supplied holdout was not used.",
        "",
        "## Configuration",
        "",
        mode_line,
        f"- Policy retrieval: `{meta['embedding']['model_name']}` at revision "
        f"`{meta['embedding']['revision']}`, top-k {meta['top_k']}, CPU",
        f"- Hybrid templates: {', '.join(meta['hybrid_templates'])}",
        f"- Dev set: {meta['questions']} questions "
        f"({s['answerable_total']} answerable, {s['unanswerable_total']} unanswerable)",
        "",
        "## Headline counts",
        "",
        "| Metric | Result |",
        "| --- | ---: |",
        f"| Answerable questions answered | **{s['answerable_answered']}/{s['answerable_total']}** |",
        f"| **Answerable questions rejected (false abstentions)** | **{s['answerable_rejected']}** "
        f"|",
        f"| **Unanswerable questions answered (false answers)** | **{s['unanswerable_answered']}** |",
        f"| Unanswerable questions abstained | **{s['unanswerable_abstained']}/{s['unanswerable_total']}** |",
        f"| Answerable answers citing the expected policy section | "
        f"{s['answerable_source_matches']}/{s['answerable_total']} |",
        f"| Route mismatches | {len(s['route_mismatches'])} |",
        f"| Source-check failures on answered questions | {len(s['verification_failures'])} |",
    ]
    if is_llm:
        fb = s["llm_fallbacks"]
        fb_ids = ", ".join(fb["ids"]) if fb["ids"] else "none"
        u = s["usage"]
        lines.extend(
            [
                f"| LLM path fell back to offline (`offline_fallback`) | **{fb['total']}** "
                f"({fb_ids}) |",
                f"| Fallbacks that still produced a grounded answer | {fb['answered']} |",
                f"| Fallbacks that abstained | {fb['abstained']} |",
                f"| LLM calls / tokens / cost | {u['llm_calls_total']} / {u['tokens_total']} / "
                f"${u['cost_usd_total']:.6f} |",
            ]
        )
    lines.extend(
        [
            f"| Latency avg / p50 / max | {s['latency_ms']['avg_ms']} / "
            f"{s['latency_ms']['p50_ms']} / {s['latency_ms']['max_ms']} ms |",
            "",
            "## Method breakdown",
            "",
            "| Method | Questions |",
            "| --- | ---: |",
        ]
    )
    for method, count in s["method_counts"].items():
        lines.append(f"| `{method}` | {count} |")
    if is_llm and s["llm_fallbacks"]["details"]:
        lines.extend(
            [
                "",
                "## LLM fallback details",
                "",
                "| ID | Answerable | Answered | Reason | Answer excerpt |",
                "| --- | --- | --- | --- | --- |",
            ]
        )
        for row in s["llm_fallbacks"]["details"]:
            lines.append(
                f"| {row['id']} | {'yes' if row['answerable'] else 'no'} | "
                f"{'yes' if row['answered'] else 'no'} | "
                f"{_short(row['fallback_reason'] or '—', 70)} | "
                f"{_short(row['answer_excerpt'], 70)} |"
            )
    lines.extend(
        [
            "",
            "## By question type",
            "",
            "| Type | Answerable | Answered | Rejected | Unanswerable | False answers |",
            "| --- | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for kind, g in s["by_type"].items():
        lines.append(
            f"| {kind} | {g['answerable']} | {g['answerable_answered']} | "
            f"{g['answerable_rejected']} | {g['unanswerable']} | {g['unanswerable_answered']} |"
        )
    lines.extend(
        [
            "",
            "## By language",
            "",
            "| Lang | Answerable | Answered | Rejected | Unanswerable | False answers |",
            "| --- | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for lang, g in s["by_lang"].items():
        lines.append(
            f"| {lang} | {g['answerable']} | {g['answerable_answered']} | "
            f"{g['answerable_rejected']} | {g['unanswerable']} | {g['unanswerable_answered']} |"
        )

    lines.extend(
        [
            "",
            "## Per-question results",
            "",
            "| ID | Lang | Type | Route | Answered | Source match | Verification | Reason / notes |",
            "| --- | --- | --- | --- | --- | --- | --- | --- |",
        ]
    )
    for r in rows:
        route = f"{r['intent']}/{r['focus']}"
        source_match = "—" if r["source_match"] is None else ("yes" if r["source_match"] else "no")
        note = r["abstain_reason"] or (
            "; ".join(r["sources"]) if r["sources"] else (r["retrieval_status"] or "")
        )
        if r["answerable"] and not r["answered"]:
            note = f"REJECTED: {note}"
        if not r["answerable"] and r["answered"]:
            note = f"FALSE ANSWER: {note}"
        if r.get("llm_fallback"):
            note = f"LLM_FALLBACK: {note}"
        lines.append(
            f"| {r['id']} | {r['lang']} | {r['type']} | `{route}` | "
            f"{'yes' if r['answered'] else 'no'} | {source_match} | "
            f"{r['verification_status']} | {_short(note, 88)} |"
        )

    rejected = s["answerable_rejected_ids"]
    false_answers = s["unanswerable_answered_ids"]
    fallback_ids = s["llm_fallbacks"]["ids"]
    lines.extend(
        [
            "",
            "## Failure details",
            "",
            f"- Answerable questions rejected: {', '.join(rejected) if rejected else 'none'}.",
            f"- Unanswerable questions answered: {', '.join(false_answers) if false_answers else 'none'}.",
            f"- LLM path fell back to offline: {', '.join(fallback_ids) if fallback_ids else 'none'} "
            f"({s['llm_fallbacks']['total']}).",
            "",
            "## Notes and limitations",
            "",
        ]
    )
    if is_llm:
        lines.append(
            "- LLM mode (`--mode llm`) asks the model to judge answerability first and only then "
            "draft; the verifier source-checks citations and numbers separately. Any LLM transport/"
            "JSON error, empty answer, or draft that fails the source check falls back to the "
            "conservative offline extractor (`method: offline_fallback`), which may answer "
            "extractively or abstain. Fallback counts above are the `offline_fallback` rows."
        )
    else:
        lines.append(
            "- Offline mode is deliberately conservative: an extractive answer is returned only when a "
            "same-language retrieved chunk lexically covers enough of the question's content words "
            "(`OFFLINE_MIN_LEXICAL_COVERAGE` / `OFFLINE_MIN_MATCHED_TOKENS`). Cross-lingual questions "
            "that retrieve the opposite-language chunk correctly still abstain offline; LLM mode is "
            "where cross-lingual policy answers are produced."
        )
    lines.extend(
        [
            "- Retrieval scores never decide not-found on their own: `MIN_CHUNK_SCORE` only discards "
            "clearly unrelated chunks; answerability is judged by the policy agent (LLM mode) or the "
            "conservative offline guard. In LLM mode the model is asked to judge answerability before "
            "drafting; the verifier then source-checks citations and numbers separately.",
            "- The verifier is a source check, not answerability or truth: it checks that citation "
            "indices map to retrieved chunks, source quotes are exact substrings, and every number "
            "appears in the cited excerpts (or, for hybrids, the SQL row / cited policy excerpt).",
            "- Latency includes a one-time cold start on the first requests (first database connection "
            "and local E5 model load); the median (p50) is the warm per-question latency.",
            "- Hybrid answers are deterministic localized templates over the two closed, schema-confirmed "
            "families (free-shipping threshold and 24-hour refund SLA); their policy excerpt is found by "
            "corpus metadata lookup, so they work without the embedding runtime.",
            "- Holdout questions were not used for tuning, thresholds, prompts, chunking or retrieval.",
            "",
        ]
    )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run policy RAG answer evaluation on the dev set")
    parser.add_argument("--questions", default=str(DEV_QUESTIONS_PATH))
    parser.add_argument("--out", default=None, help="defaults to rag_answer_results[_llm].json")
    parser.add_argument("--report", default=None, help="defaults to rag_answer_report[_llm].md")
    parser.add_argument("--limit", type=int, default=0, help="debug: only the first N dev questions")
    parser.add_argument(
        "--mode",
        choices=("offline", "llm"),
        default="offline",
        help="offline forces no LLM key; llm uses the configured LLM env vars",
    )
    parser.add_argument(
        "--delay", type=float, default=0.0,
        help="seconds to wait between questions in LLM mode (provider rate limits)",
    )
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
    items = doc["questions"][: args.limit] if args.limit else doc["questions"]

    original_key = settings.llm_api_key
    if not is_llm:
        settings.llm_api_key = None  # force the deterministic offline path
    reset_runtime_cache()
    rows: list[dict[str, Any]] = []
    try:
        prefix = "rag-answer-eval-llm" if is_llm else "rag-answer-eval"
        for idx, item in enumerate(items):
            row = evaluate_question(item, conversation_prefix=prefix)
            rows.append(row)
            if is_llm:
                print(
                    f"[{row['id']:>3}] {row['method']:<16} answered={str(row['answered']):<5} "
                    f"{row['metrics_latency_ms']:.0f} ms  {row['question'][:64]}",
                    flush=True,
                )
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
        "offline_engine": not is_llm,
        "questions": len(items),
        "top_k": TOP_K,
        "hybrid_templates": ["free_shipping_threshold", "refund_processing_sla"],
        "embedding": {
            "model_name": MODEL_NAME,
            "revision": MODEL_REVISION,
            "dimension": MODEL_DIM,
            "device": "cpu",
            "query_prefix": QUERY_PREFIX,
            "passage_prefix": PASSAGE_PREFIX,
        },
        "holdout_used_for_tuning": False,
    }
    results = {"meta": meta, "summary": summary, "questions": rows}
    Path(out_path).write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    Path(report_path).write_text(render_report(results), encoding="utf-8")

    print(f"\n==== POLICY RAG ANSWER DEV SUMMARY ({'llm' if is_llm else 'offline'}) ====")
    print(
        f"answerable: {summary['answerable_answered']}/{summary['answerable_total']} answered | "
        f"rejected={summary['answerable_rejected']} {summary['answerable_rejected_ids']} | "
        f"source_matches={summary['answerable_source_matches']}/{summary['answerable_total']}"
    )
    print(
        f"unanswerable: {summary['unanswerable_abstained']}/{summary['unanswerable_total']} abstained | "
        f"answered={summary['unanswerable_answered']} {summary['unanswerable_answered_ids']}"
    )
    if is_llm:
        fb = summary["llm_fallbacks"]
        u = summary["usage"]
        print(
            f"llm_fallbacks={fb['total']} ({', '.join(fb['ids']) or 'none'}) | "
            f"fallback_answered={fb['answered']} fallback_abstained={fb['abstained']} | "
            f"methods={summary['method_counts']}"
        )
        print(
            f"llm_calls={u['llm_calls_total']} tokens={u['tokens_total']} "
            f"cost=${u['cost_usd_total']:.6f}"
        )
    print(
        f"route_mismatches={len(summary['route_mismatches'])} "
        f"verification_failures={len(summary['verification_failures'])} "
        f"latency_avg={summary['latency_ms']['avg_ms']}ms"
    )
    for row in rows:
        if row["answerable"] and not row["answered"]:
            print(f"  REJECTED {row['id']} {row['lang']} {row['question']!r}: {row['abstain_reason']}")
        if not row["answerable"] and row["answered"]:
            print(f"  FALSE ANSWER {row['id']} {row['lang']} {row['question']!r}: {row['sources']}")
        if row.get("llm_fallback"):
            print(
                f"  FALLBACK {row['id']} {row['lang']} method={row['method']} "
                f"answered={row['answered']}: {row['fallback_reason'][:140]}"
            )
    print(f"\nresults -> {out_path}")
    print(f"report  -> {report_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
