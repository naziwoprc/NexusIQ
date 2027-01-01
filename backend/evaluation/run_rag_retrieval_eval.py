"""Compare BM25, local multilingual E5 embeddings and RRF hybrid retrieval on the dev set.

The dev set is the only tuning set. A separately supplied 10-question holdout must not be
read or evaluated by this script during tuning.

Usage (from backend/):
    python -m evaluation.run_rag_retrieval_eval
"""
from __future__ import annotations

import argparse
import json
import math
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.rag.corpus import PolicyChunk, load_corpus
from app.rag.embeddings import (
    MODEL_DIM,
    MODEL_NAME,
    MODEL_REVISION,
    PASSAGE_PREFIX,
    QUERY_PREFIX,
    E5Embedder,
)
from app.rag.retrieval import HybridRetriever, RetrievalResult, Retriever, build_retrievers

EVAL_DIR = Path(__file__).resolve().parent
DEV_QUESTIONS_PATH = EVAL_DIR / "rag_dev_questions.json"
DEFAULT_OUT = EVAL_DIR / "rag_retrieval_results.json"
DEFAULT_REPORT = EVAL_DIR / "rag_retrieval_report.md"


def _display_path(path: Path) -> str:
    """Backend-relative POSIX path for reports, so artifacts contain no machine paths."""
    resolved = path.resolve()
    try:
        return resolved.relative_to(EVAL_DIR.parent).as_posix()
    except ValueError:
        return resolved.as_posix()
METHODS = ("bm25", "embedding", "hybrid")


def _expected_lang(item: dict[str, Any]) -> str:
    return str(item.get("target_lang") or item["lang"])


def _is_relevant(chunk: PolicyChunk, item: dict[str, Any]) -> bool:
    expected = item.get("expected")
    if not expected:
        return False
    return (
        chunk.policy_key == expected.get("policy_key")
        and chunk.section_id == expected.get("section")
        and chunk.lang == _expected_lang(item)
    )


def _relevant_rank(result: RetrievalResult, item: dict[str, Any]) -> int | None:
    for hit in result.hits:
        if _is_relevant(hit.chunk, item):
            return hit.rank
    return None


def _ranking_metrics(ranks: list[int | None]) -> dict[str, Any]:
    total = len(ranks)
    if not total:
        return {"n": 0, "recall_at_k": 0.0, "mrr": 0.0, "ndcg": 0.0}
    recall = sum(1 for rank in ranks if rank is not None) / total
    mrr = sum((1.0 / rank) for rank in ranks if rank is not None) / total
    ndcg = sum((1.0 / math.log2(rank + 1)) for rank in ranks if rank is not None) / total
    return {
        "n": total,
        "recall_at_k": round(recall, 4),
        "mrr": round(mrr, 4),
        "ndcg": round(ndcg, 4),
    }


def _roc_auc(positives: list[float], negatives: list[float]) -> float | None:
    if not positives or not negatives:
        return None
    wins = 0.0
    for pos in positives:
        for neg in negatives:
            if pos > neg:
                wins += 1.0
            elif pos == neg:
                wins += 0.5
    return round(wins / (len(positives) * len(negatives)), 4)


def choose_threshold(positives: list[float], negatives: list[float]) -> float:
    """Pick a dev-only confidence threshold maximizing balanced accuracy.

    A question is answered when confidence >= threshold; otherwise it abstains.
    """
    if not positives or not negatives:
        return 0.0
    values = sorted(set(positives + negatives))
    candidates = [values[0] - 1e-6]
    candidates.extend((a + b) / 2.0 for a, b in zip(values, values[1:]))
    candidates.append(values[-1] + 1e-6)
    best_threshold = candidates[0]
    best_score = -1.0
    for threshold in candidates:
        tpr = sum(1 for value in positives if value >= threshold) / len(positives)
        tnr = sum(1 for value in negatives if value < threshold) / len(negatives)
        score = 0.5 * (tpr + tnr)
        if score > best_score:
            best_score = score
            best_threshold = threshold
    return round(float(best_threshold), 6)


def _latency_stats(values: list[float]) -> dict[str, float]:
    if not values:
        return {"avg_ms": 0.0, "p95_ms": 0.0}
    ordered = sorted(values)
    idx = min(len(ordered) - 1, math.ceil(0.95 * len(ordered)) - 1)
    return {
        "avg_ms": round(statistics.mean(ordered), 2),
        "p95_ms": round(ordered[idx], 2),
    }


def evaluate_method(
    method: str,
    retriever: Retriever,
    items: list[dict[str, Any]],
    *,
    k: int,
) -> dict[str, Any]:
    per_question: list[dict[str, Any]] = []
    latencies: list[float] = []
    for item in items:
        allowed_langs = [item["target_lang"]] if item.get("cross_lingual") and item.get("target_lang") else None
        started = time.perf_counter()
        result = retriever.retrieve(item["question"], k=k, allowed_langs=allowed_langs)
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        latencies.append(elapsed_ms)
        rank = None if item.get("unanswerable") else _relevant_rank(result, item)
        per_question.append(
            {
                "id": item["id"],
                "lang": item["lang"],
                "type": item["type"],
                "unanswerable": bool(item.get("unanswerable")),
                "cross_lingual": bool(item.get("cross_lingual")),
                "target_lang": item.get("target_lang"),
                "expected_lang": _expected_lang(item) if not item.get("unanswerable") else None,
                "expected": item.get("expected"),
                "confidence": round(float(result.confidence), 6),
                "relevant_rank": rank,
                "latency_ms": round(elapsed_ms, 2),
                "hits": [hit.to_dict() for hit in result.hits],
            }
        )

    positives = [entry for entry in per_question if not entry["unanswerable"]]
    negatives = [entry for entry in per_question if entry["unanswerable"]]
    cross = [entry for entry in positives if entry["cross_lingual"]]
    same_language = [entry for entry in positives if not entry["cross_lingual"]]

    pos_conf = [entry["confidence"] for entry in positives]
    neg_conf = [entry["confidence"] for entry in negatives]
    threshold = choose_threshold(pos_conf, neg_conf)
    for entry in per_question:
        entry["abstain"] = bool(entry["unanswerable"] and entry["confidence"] < threshold)
        entry["answered"] = bool(not entry["unanswerable"] and entry["confidence"] >= threshold)

    def subset_metrics(entries: list[dict[str, Any]]) -> dict[str, Any]:
        metrics = _ranking_metrics([entry["relevant_rank"] for entry in entries])
        metrics["at_k"] = int(k)
        return metrics

    directions: dict[str, dict[str, Any]] = {}
    for direction, entries in (
        ("en->fa", [entry for entry in cross if entry["lang"] == "en" and entry["target_lang"] == "fa"]),
        ("fa->en", [entry for entry in cross if entry["lang"] == "fa" and entry["target_lang"] == "en"]),
    ):
        directions[direction] = subset_metrics(entries)

    return {
        "method": method,
        "metrics": {
            "positive": subset_metrics(positives),
            "same_language": subset_metrics(same_language),
            "cross_lingual": subset_metrics(cross),
            "cross_lingual_directions": directions,
            "negative": {
                "n": len(negatives),
                "threshold": threshold,
                "abstain_rate": round(
                    sum(1 for entry in negatives if entry["abstain"]) / len(negatives), 4
                ) if negatives else 0.0,
                "false_answer_rate": round(
                    sum(1 for entry in negatives if not entry["abstain"]) / len(negatives), 4
                ) if negatives else 0.0,
                "positive_answer_rate": round(
                    sum(1 for entry in positives if entry["answered"]) / len(positives), 4
                ) if positives else 0.0,
            },
            "roc_auc": _roc_auc(pos_conf, neg_conf),
            "latency_ms": _latency_stats(latencies),
        },
        "questions": per_question,
    }


def _fmt_num(value: Any, *, signed: bool = False) -> str:
    if value is None:
        return "—"
    return f"{value:.4f}"


def _short_question(text: str, limit: int = 64) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def render_report(summary: dict[str, Any], items: list[dict[str, Any]]) -> str:
    meta = summary["meta"]
    lines: list[str] = [
        "# NexusIQ policy RAG retrieval comparison (dev)",
        "",
        f"- Generated: {meta['generated_at']}",
        f"- Dev set: {meta['questions_path']} ({meta['questions']} questions: {meta['positive_questions']} answerable, {meta['negative_questions']} unanswerable)",
        f"- Corpus: {meta['documents']} policy docs in 5 topics × EN/FA, {meta['chunks']} chunks",
        f"- Embedding model: `{meta['embedding']['model_name']}` revision `{meta['embedding']['revision']}` "
        f"(dim {meta['embedding']['dimension']}, device {meta['embedding']['device']})",
        f"- Prefixes: `{meta['embedding']['query_prefix']}` for queries, `{meta['embedding']['passage_prefix']}` for passages",
        f"- Top-k: {meta['k']}",
        "- Feature hashing was not used; the embedding method is a real local multilingual model.",
        "- Thresholds for negative abstention were tuned on this dev set only; the user-written 10-question holdout was not used.",
        "",
        "## Summary",
        "",
        "| Method | Pos Recall@k | Pos MRR | Pos nDCG | Cross Recall@k | Cross MRR | Neg abstain | Pos answered | ROC-AUC | Avg ms |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    rows = summary["methods"]
    for method in METHODS:
        m = rows[method]["metrics"]
        pos = m["positive"]
        cross = m["cross_lingual"]
        neg = m["negative"]
        lines.append(
            f"| {method} | {_fmt_num(pos['recall_at_k'])} | {_fmt_num(pos['mrr'])} | {_fmt_num(pos['ndcg'])} | "
            f"{_fmt_num(cross['recall_at_k'])} | {_fmt_num(cross['mrr'])} | "
            f"{_fmt_num(neg['abstain_rate'])} (thr {neg['threshold']:.4f}) | {_fmt_num(neg['positive_answer_rate'])} | "
            f"{_fmt_num(m['roc_auc'])} | {m['latency_ms']['avg_ms']:.1f} |"
        )

    lines.extend(
        [
            "",
            "## Cross-lingual retrieval by direction",
            "",
            "| Method | Direction | n | Recall@k | MRR | nDCG |",
            "| --- | --- | ---: | ---: | ---: | ---: |",
        ]
    )
    for method in METHODS:
        directions = rows[method]["metrics"]["cross_lingual_directions"]
        for direction in ("en->fa", "fa->en"):
            d = directions[direction]
            lines.append(
                f"| {method} | {direction} | {d['n']} | {_fmt_num(d['recall_at_k'])} | {_fmt_num(d['mrr'])} | {_fmt_num(d['ndcg'])} |"
            )

    lines.extend(
        [
            "",
            "## Answerable dev questions",
            "",
            "| ID | Lang | Target | Type | Question | Expected | BM25 rank | Embedding rank | Hybrid rank |",
            "| --- | --- | --- | --- | --- | --- | ---: | ---: | ---: |",
        ]
    )
    by_id = {item["id"]: item for item in items}
    for qid, item in by_id.items():
        if item.get("unanswerable"):
            continue
        expected = item["expected"]
        expected_label = f"{expected['policy_key']}/{expected['section']} ({_expected_lang(item)})"
        ranks = {
            method: next(entry for entry in rows[method]["questions"] if entry["id"] == qid)["relevant_rank"]
            for method in METHODS
        }
        lines.append(
            f"| {qid} | {item['lang']} | {item.get('target_lang') or 'same'} | {item['type']} | "
            f"{_short_question(item['question'])} | {expected_label} | "
            f"{ranks['bm25'] if ranks['bm25'] is not None else 'MISS'} | "
            f"{ranks['embedding'] if ranks['embedding'] is not None else 'MISS'} | "
            f"{ranks['hybrid'] if ranks['hybrid'] is not None else 'MISS'} |"
        )

    lines.extend(
        [
            "",
            "## Unanswerable dev questions (near-topic negatives)",
            "",
            "| ID | Lang | Near topic | Question | BM25 conf / abstain | Embedding conf / abstain | Hybrid conf / abstain |",
            "| --- | --- | --- | --- | --- | --- | --- |",
        ]
    )
    for qid, item in by_id.items():
        if not item.get("unanswerable"):
            continue
        cells = []
        for method in METHODS:
            entry = next(e for e in rows[method]["questions"] if e["id"] == qid)
            cells.append(f"{entry['confidence']:.4f} / {'ABSTAIN' if entry['abstain'] else 'ANSWER'}")
        lines.append(
            f"| {qid} | {item['lang']} | {item.get('near_topic', '—')} | {_short_question(item['question'], 56)} | "
            + " | ".join(cells)
            + " |"
        )

    lines.extend(
        [
            "",
            "## Notes",
            "",
            "- BM25 is lexical and cannot match a Persian query to an English document (or vice versa); "
            "the cross-lingual direction table isolates that limitation by restricting candidates to the opposite language.",
            "- The hybrid method ranks with Reciprocal Rank Fusion (k=60); its abstention confidence is the average of the "
            "top fused chunk's normalised BM25 score and its E5 cosine similarity.",
            "- Negative scores and thresholds are dev-only diagnostics. A high ROC-AUC does not mean the system answers "
            "correctly; it only shows how separable answerable and unanswerable queries were on this dev set.",
            "- The holdout must be evaluated once after the retriever choice and thresholds are frozen.",
            "",
        ]
    )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run policy RAG retrieval comparison on the dev set")
    parser.add_argument("--questions", default=str(DEV_QUESTIONS_PATH))
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--report", default=str(DEFAULT_REPORT))
    parser.add_argument("--k", type=int, default=4)
    parser.add_argument("--model", default=MODEL_NAME)
    parser.add_argument("--revision", default=MODEL_REVISION)
    parser.add_argument("--limit", type=int, default=0, help="debug: only the first N dev questions")
    args = parser.parse_args(argv)

    questions_path = Path(args.questions)
    doc = json.loads(questions_path.read_text(encoding="utf-8"))
    items = doc["questions"][: args.limit] if args.limit else doc["questions"]
    chunks = load_corpus()
    embedder = E5Embedder(args.model, revision=args.revision)
    retrievers = build_retrievers(chunks, embedder=embedder)

    summary_methods: dict[str, Any] = {}
    for method in METHODS:
        summary_methods[method] = evaluate_method(method, retrievers[method], items, k=args.k)

    by_id = {item["id"]: item for item in items}
    meta = {
        "suite": doc["name"],
        "suite_version": doc["version"],
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "questions_path": _display_path(questions_path),
        "questions": len(items),
        "positive_questions": sum(1 for item in items if not item.get("unanswerable")),
        "negative_questions": sum(1 for item in items if item.get("unanswerable")),
        "cross_lingual_questions": sum(1 for item in items if item.get("cross_lingual")),
        "chunks": len(chunks),
        "documents": len({chunk.source_path for chunk in chunks}),
        "k": args.k,
        "embedding": {
            "model_name": args.model,
            "revision": args.revision,
            "dimension": MODEL_DIM,
            "device": "cpu",
            "query_prefix": QUERY_PREFIX,
            "passage_prefix": PASSAGE_PREFIX,
        },
        "holdout_used_for_tuning": False,
    }
    summary = {"meta": meta, "methods": summary_methods}
    Path(args.out).write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    Path(args.report).write_text(render_report(summary, items), encoding="utf-8")

    print("\n==== RETRIEVAL DEV SUMMARY ====")
    print(f"questions: {meta['questions']} ({meta['positive_questions']} answerable / {meta['negative_questions']} unanswerable)")
    print(f"corpus: {meta['documents']} documents / {meta['chunks']} chunks")
    print(f"k={meta['k']}\n")
    print(f"{'method':<10} {'posR@k':>7} {'posMRR':>7} {'crossR@k':>9} {'crossMRR':>9} {'negAbstain':>10} {'posAns':>7} {'AUC':>6} {'avgMs':>7}")
    for method in METHODS:
        m = summary_methods[method]["metrics"]
        neg = m["negative"]
        print(
            f"{method:<10} {m['positive']['recall_at_k']:>7.4f} {m['positive']['mrr']:>7.4f} "
            f"{m['cross_lingual']['recall_at_k']:>9.4f} {m['cross_lingual']['mrr']:>9.4f} "
            f"{neg['abstain_rate']:>10.4f} {neg['positive_answer_rate']:>7.4f} "
            f"{(m['roc_auc'] if m['roc_auc'] is not None else -1):>6.4f} {m['latency_ms']['avg_ms']:>7.1f}"
        )
    print(f"\nresults -> {args.out}")
    print(f"report  -> {args.report}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
