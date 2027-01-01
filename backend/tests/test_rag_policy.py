"""Tests for the policy RAG feature: corpus, routing, citations, hybrid templates, verifier.

These tests deliberately do not require the optional embedding runtime or model weights.
The single real-E5 test is skipped unless ``RAG_REAL_MODEL_TESTS=1`` is set (the separate
RAG CI job sets it after downloading only the required model files).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from app.agents import graph as graph_module
from app.agents import hybrid as hybrid_module
from app.agents import policy as policy_module
from app.agents.graph import run_copilot
from app.agents.hybrid import (
    hybrid_answer,
    normalize_period_text,
    plan_hybrid,
    resolve_hybrid_period,
)
from app.agents.llm import UsageTracker
from app.agents.policy import (
    NOT_FOUND_MESSAGES,
    UNAVAILABLE_MESSAGES,
    answer_policy,
    answer_policy_offline,
    excerpt_from_chunk,
    excerpts_from_hits,
)
from app.agents.router import offline_route
from app.agents.verifier import (
    verify_hybrid_answer,
    verify_policy_answer,
    verify_sources,
)
from app.config import settings
from app.rag.corpus import load_corpus
from app.rag.embeddings import EmbeddingUnavailableError, E5Embedder
from app.rag.policy_rules import (
    FREE_SHIPPING_THRESHOLD_USD,
    HYBRID_POLICY_TARGETS,
    HYBRID_TYPES,
    REFUND_PROCESSING_SLA_HOURS,
)
from app.rag.retrieval import RetrievalHit, RetrievalResult
from app.rag.runtime import find_policy_chunk, reset_runtime_cache
from app.rag.text import normalize_text
from app.sqlguard.guard import validate_sql

BACKEND_DIR = Path(__file__).resolve().parents[1]
DEV_SET = BACKEND_DIR / "evaluation" / "rag_dev_questions.json"


def _dev_questions() -> list[dict[str, Any]]:
    return json.loads(DEV_SET.read_text(encoding="utf-8"))["questions"]


def _dev_question(qid: str) -> dict[str, Any]:
    return next(q for q in _dev_questions() if q["id"] == qid)


def _excerpt(policy_key: str, section_id: str, lang: str) -> dict[str, Any]:
    chunk = find_policy_chunk(policy_key, section_id, lang=lang)
    assert chunk is not None, (policy_key, section_id, lang)
    return excerpt_from_chunk(chunk, index=1)


def _hit(chunk: Any, rank: int = 1, confidence: float = 0.9) -> RetrievalHit:
    return RetrievalHit(
        chunk=chunk,
        rank=rank,
        score=confidence,
        confidence=confidence,
        dense_score=confidence,
    )


# --------------------------------------------------------------------------- corpus / rules
def test_corpus_matches_policy_rules_and_is_synthetic_bilingual() -> None:
    chunks = load_corpus()
    assert len(HYBRID_TYPES) == 2
    assert set(HYBRID_POLICY_TARGETS) == set(HYBRID_TYPES)
    assert all(chunk.synthetic for chunk in chunks)
    assert {chunk.lang for chunk in chunks} == {"en", "fa"}
    assert len({chunk.policy_key for chunk in chunks}) == 5
    for policy_key in {c.policy_key for c in chunks}:
        for lang in ("en", "fa"):
            sections = [c for c in chunks if c.policy_key == policy_key and c.lang == lang]
            assert len(sections) == 4, (policy_key, lang)

    for template, target in HYBRID_POLICY_TARGETS.items():
        for lang in ("en", "fa"):
            matches = [
                c
                for c in chunks
                if c.policy_key == target["policy_key"]
                and c.section_id == target["section_id"]
                and c.lang == lang
            ]
            assert len(matches) == 1, (template, lang)
            text = normalize_text(matches[0].text)
            if template == "free_shipping_threshold":
                assert str(FREE_SHIPPING_THRESHOLD_USD) in text
            else:
                assert str(REFUND_PROCESSING_SLA_HOURS) in text


# --------------------------------------------------------------------------- routing separation
def test_policy_and_hybrid_routes_are_separate_from_analytics() -> None:
    assert offline_route("Why did revenue drop this month?").intent == "investigate"
    assert offline_route("What was net revenue in June 2026?").intent == "analytics"

    for item in _dev_questions():
        decision = offline_route(item["question"])
        if item["type"] == "hybrid":
            expected_focus = (
                "free_shipping_threshold" if item["id"] == "D04" else "refund_processing_sla"
            )
            assert decision.intent == "hybrid", item["id"]
            assert decision.focus == expected_focus, item["id"]
        else:
            assert decision.intent == "policy", item["id"]
            assert decision.focus == "none", item["id"]


# --------------------------------------------------------------------------- offline policy answers
def test_offline_policy_answer_cites_chunk_and_exact_quote_en() -> None:
    q = _dev_question("D02")
    ex = _excerpt("returns", "return-window", "en")
    out = answer_policy_offline(q["question"], "en", [ex])

    assert out["answerable"] is True
    assert out["used_chunks"] == [ex["chunk_id"]]
    assert "[1]" in out["answer"] and "**Sources**" in out["answer"]
    assert out["sources"] and out["sources"][0]["chunk_id"] == ex["chunk_id"]
    assert out["sources"][0]["quote"] in ex["text"]
    assert verify_policy_answer(out["body"], [ex])["status"] == "verified"
    assert verify_sources(out["sources"], [ex])["status"] == "verified"


def test_offline_policy_answer_uses_localized_sources_fa() -> None:
    q = _dev_question("D06")
    ex = _excerpt("shipping", "free-shipping", "fa")
    out = answer_policy_offline(q["question"], "fa", [ex])

    assert out["answerable"] is True
    assert "**منابع**" in out["answer"]
    assert "**Sources**" not in out["answer"]
    assert out["sources"] and out["sources"][0]["chunk_id"] == ex["chunk_id"]
    assert out["sources"][0]["lang"] == "fa"
    assert out["sources"][0]["quote"] in ex["text"]
    assert verify_policy_answer(out["body"], [ex])["status"] == "verified"
    assert verify_sources(out["sources"], [ex])["status"] == "verified"


def test_offline_guard_abstains_on_near_topic_unanswerable() -> None:
    q = _dev_question("D16")
    ex = _excerpt("shipping", "free-shipping", "fa")
    out = answer_policy_offline(q["question"], "fa", [ex])

    assert out["answerable"] is False
    assert out["sources"] == [] and out["used_chunks"] == []
    assert out["reason"] == "offline_lexical_guard"
    assert out["answer"] == NOT_FOUND_MESSAGES["fa"]


def test_offline_guard_requires_same_language_excerpt() -> None:
    q = _dev_question("D02")  # English question, answerable
    ex_en = _excerpt("returns", "return-window", "en")
    ex_fa = _excerpt("returns", "return-window", "fa")
    # Even with the right topic in Persian, an English offline answer must use English text.
    assert answer_policy_offline(q["question"], "en", [ex_en])["answerable"] is True
    out = answer_policy_offline(q["question"], "en", [ex_fa])
    assert out["answerable"] is False
    assert out["reason"] == "offline_lexical_guard"


# --------------------------------------------------------------------------- LLM answerability-first
def _set_llm(monkeypatch: pytest.MonkeyPatch, payload: dict[str, Any]) -> dict[str, Any]:
    calls: dict[str, Any] = {}

    def fake_llm_json(system: str, user: str, usage: UsageTracker, **kwargs: Any) -> dict[str, Any]:
        calls["system"] = system
        calls["user"] = user
        calls["usage"] = usage
        return payload

    monkeypatch.setattr(settings, "llm_api_key", "test-key")
    monkeypatch.setattr(policy_module, "llm_json", fake_llm_json)
    return calls


def test_llm_policy_not_answerable_returns_not_found_without_draft(monkeypatch: pytest.MonkeyPatch) -> None:
    ex = _excerpt("shipping", "free-shipping", "en")
    calls = _set_llm(
        monkeypatch,
        {
            "answerable": False,
            "answer": "Draft that must not be returned [1].",
            "used_chunks": [ex["chunk_id"]],
            "reason": "The excerpts do not mention international shipping to Germany.",
        },
    )
    q = "Do you ship to Germany?"
    out = answer_policy(q, "en", [ex], UsageTracker())

    assert out["answerable"] is False
    assert out["method"] == "llm"
    assert out["reason"] == "llm_not_answerable"
    assert out["answer"] == NOT_FOUND_MESSAGES["en"]
    assert out["sources"] == []
    assert "answerable" in calls["system"] or "answerable" in calls["user"]
    assert "FIRST decide whether the excerpts actually answer" in calls["system"]


def test_llm_policy_answerable_draft_is_cited_and_source_checked(monkeypatch: pytest.MonkeyPatch) -> None:
    ex = _excerpt("returns", "return-window", "en")
    _set_llm(
        monkeypatch,
        {
            "answerable": True,
            "answer": "Customers may request a return within 30 calendar days of the delivery date [1].",
            "used_chunks": [ex["chunk_id"]],
            "reason": "The return window is stated in excerpt 1.",
        },
    )
    q = _dev_question("D02")["question"]
    out = answer_policy(q, "en", [ex], UsageTracker())

    assert out["answerable"] is True
    assert out["method"] == "llm"
    assert out["reason"] == "llm_verified"
    assert out["sources"] and out["sources"][0]["chunk_id"] == ex["chunk_id"]
    assert out["sources"][0]["quote"] in ex["text"]
    assert "**Sources**" in out["answer"]
    res = verify_policy_answer(out["body"], [ex])
    assert res["status"] == "verified" and res["source_check_only"] is True
    assert "answerable" not in res


def test_llm_policy_invented_number_fails_source_check_and_falls_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ex = _excerpt("returns", "return-window", "en")
    _set_llm(
        monkeypatch,
        {
            "answerable": True,
            "answer": "Customers may request a return within 45 calendar days of delivery [1].",
            "used_chunks": [ex["chunk_id"]],
            "reason": "Answerable.",
        },
    )
    q = _dev_question("D02")["question"]
    out = answer_policy(q, "en", [ex], UsageTracker())

    assert out["method"] == "offline_fallback"
    assert out["llm_fallback"] is True
    assert out["fallback_reason"] == "citation_check_failed"
    assert out["answerable"] is True
    assert "45 calendar days" not in out["answer"]
    assert "30 calendar days" in out["answer"]
    assert verify_sources(out["sources"], [ex])["status"] == "verified"


# --------------------------------------------------------------------------- hybrid templates
def test_hybrid_plans_periods_and_sql_validate_for_both_templates() -> None:
    d04 = _dev_question("D04")
    plan_free = plan_hybrid("free_shipping_threshold", d04["question"], "en")
    assert plan_free["period"]["start"] == "2026-06-01"
    assert plan_free["period"]["end"] == "2026-07-01"
    assert plan_free["period_defaulted"] is False
    sql_free = plan_free["sql"]
    for needle in ("o.status = 'completed'", "SUM(oi.line_total)", "line_total", "order_date"):
        assert needle in sql_free
    guard_free = validate_sql(sql_free)
    assert {"orders", "order_items"} <= set(guard_free.tables)
    assert "order_items" in guard_free.tables

    d08 = _dev_question("D08")
    plan_refund = plan_hybrid("refund_processing_sla", d08["question"], "fa")
    assert plan_refund["period"]["start"] == "2026-06-01"
    assert plan_refund["period"]["end"] == "2026-07-01"
    sql_refund = plan_refund["sql"]
    for needle in (
        "r.status = 'approved'", "r.refunded_at", "r.requested_at", "INTERVAL '24 hours'",
        "AS within_sla", "AS late_refunds", "AS unprocessed_refunds", "AS late_pct",
    ):
        assert needle in sql_refund, needle
    guard_refund = validate_sql(sql_refund)
    assert "refunds" in guard_refund.tables

    # Only the two closed templates exist.
    with pytest.raises(ValueError):
        hybrid_module.build_hybrid_sql("free_form", resolve_hybrid_period("x")[0])


def test_hybrid_period_defaults_and_persian_month_normalization() -> None:
    period, defaulted = resolve_hybrid_period("How many completed orders had free shipping?")
    assert defaulted is True and period.label == "June 2026"

    period, defaulted = resolve_hybrid_period("در مارس ۲۰۲۶ چند بازپرداخت تأییدشده ظرف ۲۴ ساعت صادر شد؟")
    assert defaulted is False
    assert period.start == date(2026, 3, 1)
    assert period.end_excl == date(2026, 4, 1)
    assert "March" in normalize_period_text("مارس ۲۰۲۶")


def test_hybrid_deterministic_answers_are_cited_and_source_checked() -> None:
    free_plan = plan_hybrid(
        "free_shipping_threshold",
        _dev_question("D04")["question"],
        "en",
    )
    free_chunk = find_policy_chunk("shipping", "free-shipping", lang="en")
    assert free_chunk is not None
    free_rows = [{"completed_orders": 671, "qualifying_orders": 550, "qualifying_share_pct": 81.97}]
    free_out = hybrid_answer(
        "free_shipping_threshold",
        "en",
        free_plan,
        free_rows,
        free_chunk,
        _dev_question("D04")["question"],
    )
    assert free_out["answerable"] is True
    assert free_out["sources"][0]["chunk_id"] == free_chunk.chunk_id
    for needle in ("550", "671", "81.97", "$99", "[1]", "**Sources**"):
        assert needle in free_out["answer"]
    assert (
        verify_hybrid_answer(
            free_out["answer"],
            free_rows,
            free_out["excerpt"],
            extra_texts=["June 2026", str(FREE_SHIPPING_THRESHOLD_USD)],
            sources=free_out["sources"],
        )["status"]
        == "verified"
    )

    refund_plan = plan_hybrid(
        "refund_processing_sla",
        _dev_question("D08")["question"],
        "fa",
    )
    refund_chunk = find_policy_chunk("refunds", "processing-time", lang="fa")
    assert refund_chunk is not None
    refund_rows = [{
        "approved_refunds": 36,
        "within_sla": 22,
        "late_refunds": 14,
        "unprocessed_refunds": 0,
        "within_sla_pct": 61.11,
        "late_pct": 38.89,
    }]
    refund_out = hybrid_answer(
        "refund_processing_sla",
        "fa",
        refund_plan,
        refund_rows,
        refund_chunk,
        _dev_question("D08")["question"],
    )
    assert refund_out["answerable"] is True
    assert refund_out["sources"][0]["chunk_id"] == refund_chunk.chunk_id
    for needle in ("22", "36", "61.11", "14", "38.89", "به‌موقع", "دیرتر", "[1]", "**منابع**"):
        assert needle in refund_out["answer"], needle
    assert (
        verify_hybrid_answer(
            refund_out["answer"],
            refund_rows,
            refund_out["excerpt"],
            extra_texts=["June 2026", "ژوئن 2026", str(REFUND_PROCESSING_SLA_HOURS)],
            sources=refund_out["sources"],
        )["status"]
        == "verified"
    )

    refund_en_chunk = find_policy_chunk("refunds", "processing-time", lang="en")
    assert refund_en_chunk is not None
    refund_en_plan = plan_hybrid(
        "refund_processing_sla",
        "How many approved refunds in June 2026 were issued within 24 hours?",
        "en",
    )
    refund_en_out = hybrid_answer(
        "refund_processing_sla",
        "en",
        refund_en_plan,
        refund_rows,
        refund_en_chunk,
        "How many approved refunds in June 2026 were issued within 24 hours?",
    )
    for needle in ("36", "22", "61.11", "14", "38.89", "on time", "late", "[1]", "**Sources**"):
        assert needle in refund_en_out["answer"], needle
    assert (
        verify_hybrid_answer(
            refund_en_out["answer"],
            refund_rows,
            refund_en_out["excerpt"],
            extra_texts=["June 2026", str(REFUND_PROCESSING_SLA_HOURS)],
            sources=refund_en_out["sources"],
        )["status"]
        == "verified"
    )


# --------------------------------------------------------------------------- verifier boundaries
def test_policy_verifier_checks_citations_and_numbers_only() -> None:
    ex = _excerpt("returns", "return-window", "en")
    ok = verify_policy_answer(
        "Customers may request a return within 30 calendar days of the delivery date [1].",
        [ex],
    )
    assert ok["status"] == "verified"
    assert ok["cited_chunk_ids"] == [ex["chunk_id"]]
    assert ok["source_check_only"] is True
    assert "answerable" not in ok

    missing = verify_policy_answer("Customers may request a return within 30 calendar days.", [ex])
    assert missing["status"] == "mismatch" and missing["missing_citations"] is True

    invalid = verify_policy_answer("Customers may request a return within 30 calendar days [2].", [ex])
    assert invalid["status"] == "mismatch" and invalid["invalid_citations"] == [2]

    invented = verify_policy_answer("Customers may request a return within 45 calendar days [1].", [ex])
    assert invented["status"] == "mismatch" and "45" in invented["unverified"]


def test_source_quote_check_requires_exact_substring() -> None:
    ex = _excerpt("returns", "return-window", "en")
    good = verify_sources(
        [{"index": 1, "chunk_id": ex["chunk_id"], "quote": "Customers may request a return within 30 calendar days"}],
        [ex],
    )
    assert good["status"] == "verified" and good["checked"] == 1

    bad = verify_sources(
        [{"index": 1, "chunk_id": ex["chunk_id"], "quote": "Customers may always return items for 30 days"}],
        [ex],
    )
    assert bad["status"] == "mismatch" and bad["quote_mismatches"]

    wrong_id = verify_sources(
        [{"index": 1, "chunk_id": "returns-fa#v2026-01#return-window", "quote": "Customers"}],
        [ex],
    )
    assert wrong_id["status"] == "mismatch"


def test_hybrid_verifier_checks_sql_figures_and_policy_citation() -> None:
    ex = _excerpt("shipping", "free-shipping", "en")
    rows = [{"completed_orders": 671, "qualifying_orders": 550, "qualifying_share_pct": 81.97}]
    body = (
        "Under the shipping policy, standard shipping is free from $99 [1].\n\n"
        "In June 2026, 550 of 671 completed orders (81.97%) qualified."
    )
    ok = verify_hybrid_answer(body, rows, ex, extra_texts=["June 2026"])
    assert ok["status"] == "verified" and ok["source_check_only"] is True

    invented = verify_hybrid_answer(body.replace("81.97%", "92.97%"), rows, ex, extra_texts=["June 2026"])
    assert invented["status"] == "mismatch" and "92.97" in invented["unverified"]

    uncited = verify_hybrid_answer(body.replace(" [1]", ""), rows, ex, extra_texts=["June 2026"])
    assert uncited["status"] == "mismatch" and uncited["missing_citations"] is True


# --------------------------------------------------------------------------- graph without model
def test_app_imports_without_optional_rag_dependencies() -> None:
    script = (
        "import builtins, sys\n"
        "real_import = builtins.__import__\n"
        "def guarded(name, *args, **kwargs):\n"
        "    if name == 'sentence_transformers' or name.startswith('sentence_transformers.'):\n"
        "        raise AssertionError('optional RAG dependency imported at startup')\n"
        "    return real_import(name, *args, **kwargs)\n"
        "builtins.__import__ = guarded\n"
        "import app.main\n"
        "import app.agents.graph\n"
        "assert 'sentence_transformers' not in sys.modules\n"
        "print('ok')\n"
    )
    env = dict(os.environ)
    env["PYTHONPATH"] = str(BACKEND_DIR) + os.pathsep + env.get("PYTHONPATH", "")
    proc = subprocess.run(
        [sys.executable, "-c", script],
        cwd=str(BACKEND_DIR),
        env=env,
        capture_output=True,
        text=True,
        timeout=90,
    )
    assert proc.returncode == 0, proc.stderr
    assert "ok" in proc.stdout


def test_policy_graph_abstains_when_embedding_runtime_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def unavailable(self: Any) -> Any:
        raise EmbeddingUnavailableError("sentence-transformers is not installed (test)")

    reset_runtime_cache()
    monkeypatch.setattr(E5Embedder, "_get_model", unavailable)
    try:
        p = run_copilot(_dev_question("D02")["question"], conversation_id="pytest-rag-unavailable")
    finally:
        reset_runtime_cache()

    assert p["status"] == "ok"
    assert p["intent"] == "policy" and p["focus"] == "none"
    assert p["sources"] == []
    assert p["answer"] == UNAVAILABLE_MESSAGES["en"]
    assert p["retrieval"]["status"] == "unavailable"
    assert p["verification"]["answerable"] is False
    assert p["verification"]["abstain_reason"] == "retrieval_unavailable"


def test_policy_graph_uses_retrieved_excerpts_and_verifies_provenance(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    chunk = find_policy_chunk("returns", "return-window", lang="en")
    assert chunk is not None
    fake_result = RetrievalResult(
        method="embedding",
        hits=[_hit(chunk, confidence=0.93), _hit(find_policy_chunk("shipping", "delivery-times", lang="en"), rank=2, confidence=0.73)],
        confidence=0.93,
    )
    monkeypatch.setattr(graph_module, "retrieve_policy", lambda query, k=4: fake_result)

    p = run_copilot(_dev_question("D02")["question"], conversation_id="pytest-rag-fake")
    assert p["status"] == "ok"
    assert p["intent"] == "policy" and p["method"] == "offline"
    assert p["retrieval"]["status"] == "ok" and p["retrieval"]["method"] == "embedding"
    assert p["sources"] and p["sources"][0]["chunk_id"] == chunk.chunk_id
    assert p["verification"]["status"] == "verified"
    assert p["verification"]["answerable"] is True
    assert any("Source check only" in note for note in p["verification"]["notes"])
    assert p["metrics"]["tokens"] == 0


# --------------------------------------------------------------------------- optional real E5
@pytest.mark.skipif(
    os.environ.get("RAG_REAL_MODEL_TESTS") != "1",
    reason="real E5 model test runs only in the separate RAG CI job (RAG_REAL_MODEL_TESTS=1)",
)
def test_real_e5_retrieves_dev_policy_questions() -> None:
    from app.rag.policy_rules import TOP_K
    from app.rag.runtime import retrieve_policy

    reset_runtime_cache()
    try:
        for item in _dev_questions():
            if item["type"] != "policy" or item["unanswerable"]:
                continue
            result = retrieve_policy(item["question"], k=TOP_K)
            hits = excerpts_from_hits(result)
            expected = item["expected"]
            assert any(
                ex["policy_key"] == expected["policy_key"] and ex["section_id"] == expected["section"]
                for ex in hits
            ), (item["id"], [ex["chunk_id"] for ex in hits])

        # Offline guard on dev: no near-topic unanswerable question should be answered.
        answered_unanswerable = []
        for item in _dev_questions():
            if not item["unanswerable"]:
                continue
            result = retrieve_policy(item["question"], k=TOP_K)
            out = answer_policy_offline(item["question"], item["lang"], excerpts_from_hits(result))
            if out["answerable"]:
                answered_unanswerable.append(item["id"])
        assert answered_unanswerable == []
    finally:
        reset_runtime_cache()
