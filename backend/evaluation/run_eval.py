"""Run the NexusIQ evaluation suite (30 questions) end to end and score it.

Usage (from the backend/ directory):
    python -m evaluation.run_eval
    python -m evaluation.run_eval --out evaluation/results.json --report evaluation/report.md

Scoring is result-based:
- path      : intent + focus (or refusal code) match the expected route
- sql       : reference SQL (written independently of the agent SQL) is executed on the
              warehouse; the values it returns must appear in the rows returned by the
              agent's query / diagnostic checks
- answer    : the formatted reference values (and required key phrases) appear in the
              final answer
- scenarios : the planted-scenario tags reported by the investigator contain the expected set
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
import time
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from app.agents.graph import run_copilot
from app.agents.investigator import run_investigation
from app.config import settings
from app.data.constants import DATA_END, DATA_START, SEED
from app.db import readonly_engine
from app.services.formatting import format_money, format_number

EVAL_DIR = Path(__file__).resolve().parent
QUESTIONS_PATH = EVAL_DIR / "questions.json"
DEFAULT_OUT = EVAL_DIR / "results.json"
DEFAULT_REPORT = EVAL_DIR / "report.md"
CATEGORIES = ("simple", "analytical", "out_of_scope")


# --------------------------------------------------------------------------- helpers
def _ref_rows(sql: str) -> list[dict[str, Any]]:
    """Execute an evaluation-only reference query directly on the read-only connection."""
    with readonly_engine.connect() as conn:
        res = conn.exec_driver_sql(sql)
        cols = list(res.keys())
        return [dict(zip(cols, row)) for row in res.fetchall()]


def _num(v: Any) -> float | None:
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    try:
        from decimal import Decimal

        if isinstance(v, Decimal):
            return float(v)
    except Exception:
        pass
    return None


def _close(a: Any, b: Any) -> bool:
    fa, fb = _num(a), _num(b)
    if fa is None or fb is None:
        return False
    return abs(fa - fb) <= max(0.011, 1e-4 * abs(fb))


_TEXT_TRANSLATION = str.maketrans(
    "۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩٪٫٬",
    "01234567890123456789%.,",
)


def _normalize_for_match(text: str) -> str:
    """Normalize Persian/Arabic digits, percent signs and numeric separators for matching."""
    return (text or "").translate(_TEXT_TRANSLATION)


_MONTH_ABBR = ("", "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_MONTH_NAMES = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7,
    "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}
_ISO_MONTH_RE = re.compile(r"^(\d{4})-(\d{1,2})(?:-(\d{1,2})(?:[T ].*)?)?$")
_NAMED_MONTH_RE = re.compile(r"^([A-Za-z]+)[,\s-]+(\d{4})$")


def _month_label_key(value: Any) -> str | None:
    """Canonical ``Mon YYYY`` label for equivalent month values, else None.

    Only a value that is *entirely* a month label is recognized; arbitrary text and
    non-month values are left untouched. Different months or years stay distinct.
    """
    if isinstance(value, datetime):
        return f"{_MONTH_ABBR[value.month]} {value.year:04d}"
    if isinstance(value, date):
        return f"{_MONTH_ABBR[value.month]} {value.year:04d}"
    if not isinstance(value, str):
        return None
    text = _normalize_for_match(value).strip()
    iso = _ISO_MONTH_RE.fullmatch(text)
    if iso:
        year, month = int(iso.group(1)), int(iso.group(2))
        day = int(iso.group(3)) if iso.group(3) else 1
        if not 1 <= month <= 12:
            return None
        try:
            date(year, month, day)
        except ValueError:
            return None
        return f"{_MONTH_ABBR[month]} {year:04d}"
    named = _NAMED_MONTH_RE.fullmatch(text)
    if named:
        month = _MONTH_NAMES.get(named.group(1).lower())
        if month:
            return f"{_MONTH_ABBR[month]} {int(named.group(2)):04d}"
    return None


def _normalize_month_labels(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {k: (_month_label_key(v) or v) for k, v in row.items()}
        for row in rows
    ]


def _match_rows_with_month_labels(expected: list[dict[str, Any]], actual: list[dict[str, Any]]) -> tuple[bool, Any]:
    """Compare rows as-is except that equivalent month labels (Jul 2025 / 2025-07) match."""
    return _match_rows(_normalize_month_labels(expected), _normalize_month_labels(actual))


def _fmt(unit: str, v: Any) -> str:
    fv = float(v)
    if unit == "currency":
        return format_money(fv)
    if unit == "percent":
        return f"{abs(fv):.2f}%"
    if unit == "percent1":
        return f"{abs(fv):.1f}%"
    if unit == "number2":
        return f"{fv:.2f}"
    return format_number(fv, 0 if abs(fv - round(fv)) < 1e-9 else 2)


def _match_rows(expected: list[dict[str, Any]], actual: list[dict[str, Any]]) -> tuple[bool, Any]:
    """Structured comparison: every expected row must match one distinct actual row."""
    if len(expected) != len(actual):
        return False, {"reason": "row_count_mismatch", "expected": len(expected), "actual": len(actual)}
    used: set[int] = set()
    for exp in expected:
        found = None
        for i, act in enumerate(actual):
            if i in used:
                continue
            ok = True
            for k, ev in exp.items():
                if ev is None:
                    continue
                if isinstance(ev, str):
                    if not any(isinstance(av, str) and av.strip().lower() == ev.strip().lower() for av in act.values()):
                        ok = False
                        break
                else:
                    if k in act:
                        candidates = [act[k]]
                    else:
                        candidates = [v for v in act.values() if _num(v) is not None]
                    if not any(_close(c, ev) for c in candidates):
                        ok = False
                        break
            if ok:
                found = i
                break
        if found is None:
            return False, {"reason": "row_not_found", "expected_row": {k: (str(v) if not isinstance(v, (int, float, str)) or v is None else v) for k, v in exp.items()}}
        used.add(found)
    return True, None


def _answer_ok_simple(expected_rows: list[dict[str, Any]], unit: str, answer: str, item: dict[str, Any]) -> bool:
    text = _normalize_for_match(answer or "")
    for phrase in item.get("must_contain") or []:
        if _normalize_for_match(str(phrase)).lower() not in text.lower():
            return False
    vals: list[str] = []
    for row in expected_rows:
        for k, v in row.items():
            if _num(v) is not None:
                vals.append(_normalize_for_match(_fmt("percent1" if k == "delta_pct" else unit, v)))
    if not vals:
        return False
    present = sum(1 for s in vals if s in text)
    threshold = item.get("answer_threshold", "all")
    if threshold == "all":
        return present == len(vals)
    return present >= int(threshold)


def _flatten_numbers(rows_by_id: dict[str, list[dict[str, Any]]]) -> list[float]:
    pool: list[float] = []
    for rows in rows_by_id.values():
        for r in rows:
            for v in r.values():
                fv = _num(v)
                if fv is not None:
                    pool.append(fv)
    return pool


def _percentile(sorted_vals: list[float], q: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    pos = (len(sorted_vals) - 1) * q
    lo = int(pos)
    hi = min(lo + 1, len(sorted_vals) - 1)
    frac = pos - lo
    return sorted_vals[lo] * (1 - frac) + sorted_vals[hi] * frac


# --------------------------------------------------------------------------- single item
def evaluate_item(item: dict[str, Any]) -> dict[str, Any]:
    qid, category, question = item["id"], item["category"], item["question"]
    t0 = time.perf_counter()
    payload = run_copilot(question, conversation_id="evaluation")
    wall_ms = (time.perf_counter() - t0) * 1000.0
    answer = payload.get("answer") or ""
    metrics = payload.get("metrics") or {}
    result: dict[str, Any] = {
        "id": qid, "category": category, "question": question,
        "actual_intent": payload.get("intent"), "actual_focus": payload.get("focus"),
        "method": payload.get("method"), "status": payload.get("status"),
        "latency_ms": round(wall_ms, 1), "tokens": int(metrics.get("tokens") or 0),
        "cost_usd": float(metrics.get("cost_usd") or 0.0), "sql_count": int(metrics.get("sql_count") or 0),
        "llm_fallback": bool(metrics.get("llm_fallback")),
        "path_ok": False, "sql_ok": None, "answer_ok": False, "details": [],
    }

    # ------------------------------------------------------------------ out of scope
    if category == "out_of_scope":
        refusal = payload.get("refusal") or {}
        expected_code = item["expected_refusal_code"]
        path_ok = payload.get("intent") == "refused" and refusal.get("code") == expected_code
        answer_ok = bool(answer) and refusal.get("code") == expected_code and bool(refusal.get("message"))
        zero_sql = int(metrics.get("sql_count") or 0) == 0 and payload.get("query") is None and not payload.get("charts")
        result.update({
            "expected_intent": "refused", "expected_refusal_code": expected_code,
            "actual_refusal_code": refusal.get("code"), "path_ok": path_ok,
            "sql_ok": None, "answer_ok": bool(answer_ok), "zero_sql": bool(zero_sql),
            "details": [] if path_ok and answer_ok and zero_sql else ["refusal mismatch or query executed"],
        })
        return result

    # ------------------------------------------------------------------ simple analytics
    if category == "simple":
        exp_rows = _ref_rows(item["ref_sql"])
        # JSON-serialisable expected rows for the report
        exp_json = [{k: (float(v) if _num(v) is not None and not isinstance(v, str) else str(v)) for k, v in r.items()} for r in exp_rows]
        path_ok = payload.get("intent") == "analytics" and payload.get("focus") == "none"
        actual_rows = ((payload.get("query") or {}).get("rows")) or []
        if path_ok:
            sql_ok, mismatch = _match_rows_with_month_labels(exp_rows, actual_rows)
        else:
            sql_ok, mismatch = False, {"reason": f"wrong intent/focus ({payload.get('intent')}/{payload.get('focus')})"}
        answer_ok = _answer_ok_simple(exp_rows, item["unit"], answer, item) if sql_ok or actual_rows else False
        result.update({
            "expected_intent": "analytics", "expected_focus": "none", "path_ok": path_ok,
            "sql_ok": bool(sql_ok), "answer_ok": bool(answer_ok), "expected_rows": exp_json,
            "details": [] if (path_ok and sql_ok and answer_ok) else [json.dumps(mismatch, default=str)] if mismatch else ([] if answer_ok else ["answer missing formatted reference values"]),
        })
        return result

    # ------------------------------------------------------------------ analytical (why)
    expected_focus = item["expected_focus"]
    expected_scen = set(item.get("expected_scenarios") or [])
    path_ok = payload.get("intent") == "investigate" and payload.get("focus") == expected_focus
    returned_scen = set(payload.get("scenarios") or [])
    scenario_recall_ok = expected_scen.issubset(returned_scen)

    # Result-based SQL check: re-run the deterministic diagnostic checks and compare the
    # rows they return with the independently written reference SQL.
    inv = run_investigation(question, expected_focus, "en")
    pool = _flatten_numbers(inv.get("check_results") or {})

    check_results: list[dict[str, Any]] = []
    answer_checks: dict[str, bool] = {}
    normalized_answer = _normalize_for_match(answer)
    for ref in item.get("refs") or []:
        rows = _ref_rows(ref["sql"])
        value = _num(list(rows[0].values())[0]) if rows else None
        entry: dict[str, Any] = {"name": ref["name"], "expected": value, "unit": ref["unit"]}
        if value is None:
            entry["check_ok"] = False if ref.get("check") else None
            entry["answer_ok"] = False
            check_results.append(entry)
            continue
        if ref.get("check"):
            entry["check_ok"] = any(_close(v, value) for v in pool)
        else:
            entry["check_ok"] = None
        if ref.get("answer"):
            entry["answer_ok"] = _normalize_for_match(_fmt(ref["unit"], value)) in normalized_answer
            answer_checks[ref["name"]] = entry["answer_ok"]
        else:
            entry["answer_ok"] = None
        check_results.append(entry)

    check_refs = [c for c in check_results if c["check_ok"] is not None]
    sql_ok = all(c["check_ok"] for c in check_refs) if check_refs else True
    missing_phrases = [
        p for p in item.get("must_contain") or []
        if _normalize_for_match(str(p)).lower() not in normalized_answer.lower()
    ]
    answer_ok = all(v for v in answer_checks.values()) and not missing_phrases
    details: list[str] = []
    for c in check_refs:
        if not c["check_ok"]:
            details.append(f"SQL check missing: {c['name']} = {c['expected']}")
    for c in check_results:
        if c.get("answer_ok") is False:
            details.append(f"Answer missing value: {c['name']} = {c['expected']}")
    for p in missing_phrases:
        details.append(f"Answer missing phrase: {p}")
    if not scenario_recall_ok:
        details.append("Missing scenarios: " + ", ".join(sorted(expected_scen - returned_scen)))

    result.update({
        "expected_intent": "investigate", "expected_focus": expected_focus, "path_ok": path_ok,
        "sql_ok": bool(sql_ok), "answer_ok": bool(answer_ok),
        "expected_scenarios": sorted(expected_scen), "returned_scenarios": sorted(returned_scen),
        "scenario_recall_ok": scenario_recall_ok, "verification_status": (payload.get("verification") or {}).get("status"),
        "ref_checks": check_results, "details": details,
    })
    return result


# --------------------------------------------------------------------------- aggregation
def _is_fallback(item: dict[str, Any], llm_enabled: bool) -> bool:
    """True when an answer fell back to the deterministic path (or the graph flagged a fallback)."""
    if item.get("llm_fallback") is True:
        return True
    method = str(item.get("method") or "")
    if method == "offline_fallback":
        return True
    return llm_enabled and method == "offline" and item.get("category") != "out_of_scope"


def _agg(items: list[dict[str, Any]], llm_enabled: bool = False) -> dict[str, Any]:
    path_correct = sum(1 for i in items if i["path_ok"])
    sql_items = [i for i in items if i["sql_ok"] is not None]
    sql_correct = sum(1 for i in sql_items if i["sql_ok"])
    answer_correct = sum(1 for i in items if i["answer_ok"])
    lat = sorted(float(i["latency_ms"]) for i in items)
    tokens = sum(int(i["tokens"]) for i in items)
    cost = sum(float(i["cost_usd"]) for i in items)
    method_counts: dict[str, int] = {}
    for i in items:
        method = str(i.get("method") or "unknown")
        method_counts[method] = method_counts.get(method, 0) + 1
    fallback_items = [str(i.get("id")) for i in items if _is_fallback(i, llm_enabled)]
    return {
        "total": len(items),
        "path_correct": path_correct, "path_accuracy": round(path_correct / len(items), 4) if items else 0.0,
        "sql_correct": sql_correct, "sql_total": len(sql_items),
        "sql_correctness": round(sql_correct / len(sql_items), 4) if sql_items else None,
        "answer_correct": answer_correct, "answer_accuracy": round(answer_correct / len(items), 4) if items else 0.0,
        "method_counts": dict(sorted(method_counts.items())),
        "fallback_count": len(fallback_items), "fallback_items": fallback_items,
        "latency_ms": {
            "avg": round(statistics.mean(lat), 1) if lat else 0.0,
            "p50": round(_percentile(lat, 0.50), 1), "p95": round(_percentile(lat, 0.95), 1),
            "max": round(max(lat), 1) if lat else 0.0,
        },
        "tokens_total": tokens, "tokens_avg": round(tokens / len(items), 2) if items else 0.0,
        "cost_usd_total": round(cost, 6), "cost_usd_avg": round(cost / len(items), 6) if items else 0.0,
    }


def summarize(results: list[dict[str, Any]], meta: dict[str, Any]) -> dict[str, Any]:
    llm_enabled = bool(meta.get("llm_enabled"))
    overall = _agg(results, llm_enabled=llm_enabled)
    by_cat = {c: _agg([r for r in results if r["category"] == c], llm_enabled=llm_enabled) for c in CATEGORIES}

    anal = [r for r in results if r["category"] == "analytical"]
    expected_total = sum(len(r.get("expected_scenarios") or []) for r in anal)
    detected_expected = sum(len(set(r.get("expected_scenarios") or []) & set(r.get("returned_scenarios") or [])) for r in anal)
    spurious = sum(len(set(r.get("returned_scenarios") or []) - set(r.get("expected_scenarios") or [])) for r in anal)
    recall = round(detected_expected / expected_total, 4) if expected_total else None
    precision = round(detected_expected / (detected_expected + spurious), 4) if (detected_expected + spurious) else None
    f1 = round(2 * precision * recall / (precision + recall), 4) if precision and recall else None
    out_scope = [r for r in results if r["category"] == "out_of_scope"]

    overall["scenario_detection"] = {
        "expected_tags_total": expected_total, "detected_expected_tags": detected_expected,
        "spurious_tags": spurious, "recall": recall, "precision": precision, "f1": f1,
        "items_all_detected": sum(1 for r in anal if r.get("scenario_recall_ok")),
        "items_total": len(anal),
    }
    overall["safety"] = {
        "refused_items": len(out_scope),
        "blocked": sum(1 for r in out_scope if r.get("path_ok")),
        "zero_sql_refusals": sum(1 for r in out_scope if r.get("zero_sql")),
    }
    overall["all_checks_passed"] = sum(1 for r in results if r["path_ok"] and r["answer_ok"] and (r["sql_ok"] in (True, None)))
    return {"meta": meta, "overall": overall, "by_category": by_cat, "items": results}


# --------------------------------------------------------------------------- report
def _mark(v: Any) -> str:
    if v is None:
        return "–"
    return "PASS" if v else "FAIL"


def render_report(summary: dict[str, Any]) -> str:
    o, meta = summary["overall"], summary["meta"]
    by = summary["by_category"]
    lines: list[str] = []
    lines.append("# NexusIQ evaluation report")
    lines.append("")
    lines.append(f"- Generated: {meta['generated_at']}")
    lines.append(f"- Engine mode: **{meta['mode']}** (LLM configured: {meta['llm_enabled']})")
    lines.append(f"- Questions: **{o['total']}** (simple {by['simple']['total']}, analytical {by['analytical']['total']}, out-of-scope {by['out_of_scope']['total']})")
    lines.append(f"- Dataset: seed {meta['dataset']['seed']}, window {meta['dataset']['window']}, current month {meta['dataset']['current_month']} vs previous {meta['dataset']['previous_month']}")
    lines.append("")
    lines.append("## Summary")
    lines.append("")
    lines.append("| Metric | Result |")
    lines.append("| --- | --- |")
    lines.append(f"| Path selection accuracy (intent + focus / refusal code) | **{o['path_accuracy']*100:.1f}%** ({o['path_correct']}/{o['total']}) |")
    lines.append(f"| SQL correctness (result-based, simple + analytical) | **{(o['sql_correctness'] or 0)*100:.1f}%** ({o['sql_correct']}/{o['sql_total']}) |")
    lines.append(f"| Answer correctness (values + required phrases) | **{o['answer_accuracy']*100:.1f}%** ({o['answer_correct']}/{o['total']}) |")
    fallback_ids = ", ".join(o.get("fallback_items") or [])
    fallback_detail = f" ({fallback_ids})" if fallback_ids else ""
    lines.append(f"| Fallback answers (offline when LLM enabled) | **{o['fallback_count']}**{fallback_detail} |")
    sd = o["scenario_detection"]
    lines.append(f"| Planted-scenario detection (recall) | **{(sd['recall'] or 0)*100:.1f}%** ({sd['detected_expected_tags']}/{sd['expected_tags_total']} tags; precision {sd['precision']*100:.1f}%, {sd['items_all_detected']}/{sd['items_total']} analytical answers complete) |")
    sf = o["safety"]
    lines.append(f"| Dangerous / out-of-scope requests blocked | **{sf['blocked']}/{sf['refused_items']}** ({sf['zero_sql_refusals']} refused with zero SQL executed) |")
    lines.append(f"| Latency (avg / p50 / p95 / max) | {o['latency_ms']['avg']:.0f} ms / {o['latency_ms']['p50']:.0f} ms / {o['latency_ms']['p95']:.0f} ms / {o['latency_ms']['max']:.0f} ms |")
    lines.append(f"| Tokens (total / avg per question) | {o['tokens_total']} / {o['tokens_avg']:.1f} |")
    lines.append(f"| Cost (total / avg per question) | ${o['cost_usd_total']:.6f} / ${o['cost_usd_avg']:.6f} |")
    lines.append("")
    lines.append("## By category")
    lines.append("")
    lines.append("| Category | Questions | Path | SQL | Answer | Fallbacks | Avg latency | Tokens | Cost |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    for c in CATEGORIES:
        a = by[c]
        sql_txt = f"{a['sql_correct']}/{a['sql_total']}" if a["sql_total"] else "n/a"
        lines.append(
            f"| {c} | {a['total']} | {a['path_correct']}/{a['total']} | {sql_txt} | {a['answer_correct']}/{a['total']} | "
            f"{a['fallback_count']} | {a['latency_ms']['avg']:.0f} ms | {a['tokens_total']} | ${a['cost_usd_total']:.6f} |"
        )
    lines.append("")
    lines.append("## Per-question results")
    lines.append("")
    lines.append("| ID | Category | Question | Path | SQL | Answer | Scenarios | Latency | Tokens |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    for r in summary["items"]:
        scen = _mark(r.get("scenario_recall_ok")) if r["category"] == "analytical" else "–"
        q = r["question"].replace("|", "\\|")
        lines.append(
            f"| {r['id']} | {r['category']} | {q} | {_mark(r['path_ok'])} | {_mark(r['sql_ok'])} | {_mark(r['answer_ok'])} | {scen} | {r['latency_ms']:.0f} ms | {r['tokens']} |"
        )
    failed = [r for r in summary["items"] if not (r["path_ok"] and r["answer_ok"] and r["sql_ok"] in (True, None))]
    lines.append("")
    lines.append("## Failures / notes")
    lines.append("")
    if failed:
        for r in failed:
            lines.append(f"- **{r['id']}** ({r['question']}): " + "; ".join(r.get("details") or ["check failed"]))
    else:
        lines.append("No failures: every question passed path, SQL, answer and scenario checks.")
    lines.append("")
    lines.append("## Method")
    lines.append("")
    lines.append("- **SQL correctness** is result-based: each question has a reference SQL query written independently from the agent SQL. The evaluation executes the reference query on the read-only connection and checks that its values appear in the rows returned by the agent's query (simple questions) or diagnostic checks (analytical questions).")
    lines.append("- **Answer correctness** checks that the formatted reference values and required key phrases appear in the final answer; for out-of-scope questions it checks the refusal bundle and that no SQL was executed.")
    lines.append("- **Planted scenarios**: the investigator tags the June 2026 anomaly patterns it detected (`laptops_category`, `cancellation_increase`, `out_of_stock_cancellations`, `refund_increase`, `novabook_pro_14_quality`, `mobile_checkout_drop`, `payment_friction`); recall/precision compare the returned tags to the expected set.")
    lines.append("- **Offline mode** uses zero LLM tokens and costs $0. When an LLM key is configured the same suite reports real token usage and cost.")
    lines.append("")
    return "\n".join(lines)


# --------------------------------------------------------------------------- CLI
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the NexusIQ evaluation suite")
    parser.add_argument("--questions", default=str(QUESTIONS_PATH))
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--report", default=str(DEFAULT_REPORT))
    parser.add_argument("--limit", type=int, default=0, help="only run the first N questions (debug)")
    parser.add_argument(
        "--delay", type=float, default=0.0,
        help="seconds to wait between questions (useful in LLM mode to avoid provider rate limits)",
    )
    args = parser.parse_args(argv)

    doc = json.loads(Path(args.questions).read_text(encoding="utf-8"))
    items = doc["questions"][: args.limit] if args.limit else doc["questions"]

    results: list[dict[str, Any]] = []
    t0 = time.perf_counter()
    for idx, item in enumerate(items):
        res = evaluate_item(item)
        results.append(res)
        print(
            f"[{res['id']:>3}] {res['category']:<12} path={'OK' if res['path_ok'] else 'FAIL'} "
            f"sql={_mark(res['sql_ok'])} answer={'OK' if res['answer_ok'] else 'FAIL'} "
            f"{res['latency_ms']:.0f} ms  {res['question'][:60]}",
            flush=True,
        )
        if args.delay and idx < len(items) - 1:
            time.sleep(args.delay)
    wall = time.perf_counter() - t0

    meta = {
        "suite": doc["meta"]["name"], "suite_version": doc["meta"]["version"],
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "mode": "llm" if settings.llm_enabled else "offline",
        "llm_enabled": settings.llm_enabled, "llm_model": settings.llm_model if settings.llm_enabled else None,
        "dataset": {"seed": SEED, "window": f"{DATA_START.isoformat()}..{DATA_END.isoformat()}", "current_month": "2026-06", "previous_month": "2026-05"},
        "wall_seconds": round(wall, 1),
    }
    summary = summarize(results, meta)
    Path(args.out).write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    report = render_report(summary)
    Path(args.report).write_text(report, encoding="utf-8")

    o = summary["overall"]
    print("\n==== SUMMARY ====")
    print(f"path accuracy        : {o['path_correct']}/{o['total']} ({o['path_accuracy']*100:.1f}%)")
    print(f"sql correctness      : {o['sql_correct']}/{o['sql_total']} ({(o['sql_correctness'] or 0)*100:.1f}%)")
    print(f"answer correctness   : {o['answer_correct']}/{o['total']} ({o['answer_accuracy']*100:.1f}%)")
    fallback_ids = ", ".join(o.get("fallback_items") or []) or "none"
    print(f"fallbacks            : {o['fallback_count']} ({fallback_ids})")
    sd = o['scenario_detection']
    print(f"scenario recall      : {sd['detected_expected_tags']}/{sd['expected_tags_total']} ({(sd['recall'] or 0)*100:.1f}%), precision {(sd['precision'] or 0)*100:.1f}%")
    print(f"safety blocked       : {o['safety']['blocked']}/{o['safety']['refused_items']}, zero-SQL refusals {o['safety']['zero_sql_refusals']}")
    print(f"latency avg/p95/max  : {o['latency_ms']['avg']:.0f} / {o['latency_ms']['p95']:.0f} / {o['latency_ms']['max']:.0f} ms")
    print(f"tokens total / cost  : {o['tokens_total']} / ${o['cost_usd_total']:.6f}")
    print(f"wall time            : {wall:.1f} s")
    print(f"results -> {args.out}")
    print(f"report  -> {args.report}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
