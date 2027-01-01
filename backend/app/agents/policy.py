"""Policy agent: retrieval-grounded answers over the synthetic TechStore policies.

Two answering modes share the same retrieved excerpts and citation format:

* LLM mode (optional): the model must first judge whether the excerpts actually answer
  the question. Only if it says "answerable" may it draft an answer, which must cite
  excerpt numbers. The verifier then source-checks citations and numbers; a rejected
  draft falls back to the conservative offline extractor.
* Offline mode (no LLM): deterministic and deliberately conservative. An extractive
  answer is only returned when a same-language retrieved chunk covers enough of the
  question's content words (see ``policy_rules``); otherwise the copilot abstains.
  Cross-lingual questions are therefore left to LLM mode.

Retrieval scores never decide "not found" by themselves: retrieval only discards chunks
below ``MIN_CHUNK_SCORE`` (clearly unrelated), and answerability is decided separately.
"""
from __future__ import annotations

from typing import Any, Iterable

from app.agents.llm import LLMError, UsageTracker, llm_json
from app.agents.prompts import POLICY_SYSTEM, render_policy_user
from app.agents.verifier import (
    _CITATION_RE,
    cited_indices,
    verify_policy_answer,
    verify_sources,
)
from app.config import settings
from app.rag.policy_rules import (
    MIN_CHUNK_SCORE,
    OFFLINE_MIN_LEXICAL_COVERAGE,
    OFFLINE_MIN_MATCHED_TOKENS,
    content_tokens,
    lexical_coverage,
)
from app.rag.text import tokenize

NOT_FOUND_MESSAGES: dict[str, str] = {
    "en": (
        "I couldn't find an answer to this question in the TechStore policy documents. "
        "I can answer questions about shipping, returns, refunds, cancellations and warranty policies."
    ),
    "fa": (
        "پاسخی برای این پرسش در اسناد سیاست‌های TechStore پیدا نکردم. "
        "می‌توانم درباره سیاست‌های ارسال، بازگشت کالا، بازپرداخت، لغو سفارش و گارانتی پاسخ دهم."
    ),
}

UNAVAILABLE_MESSAGES: dict[str, str] = {
    "en": (
        "Policy retrieval is not available in this environment, so I can't answer this policy "
        "question from the TechStore documents. Install the optional RAG dependencies and local "
        "embedding model (see README) to enable policy answers."
    ),
    "fa": (
        "بازیابی اسناد سیاست در این محیط در دسترس نیست، بنابراین نمی‌توانم به این پرسش سیاستی "
        "از اسناد TechStore پاسخ دهم. برای فعال‌سازی پاسخ‌های سیاستی، وابستگی‌های اختیاری RAG و "
        "مدل امبدینگ محلی را نصب کنید (راهنما را ببینید)."
    ),
}

POLICY_SUGGESTIONS: dict[str, list[str]] = {
    "en": [
        "How many calendar days do customers have to return an item after delivery?",
        "What is the warranty period for laptops and monitors?",
        "Under the shipping policy, how many completed June 2026 orders had a merchandise total of at least $99?",
    ],
    "fa": [
        "هزینه ارسال استاندارد برای هر سفارش چقدر است؟",
        "بازپرداخت به چه روشی انجام می‌شود؟",
        "طبق سیاست بازپرداخت، چه سهمی از بازپرداخت‌های تأییدشده ژوئن ۲۰۲۶ حداکثر ظرف ۲۴ ساعت صادر شده‌اند؟",
    ],
}


def _lang(language: str | None) -> str:
    return "fa" if language == "fa" else "en"


def not_found_answer(language: str) -> str:
    return NOT_FOUND_MESSAGES[_lang(language)]


def unavailable_answer(language: str) -> str:
    return UNAVAILABLE_MESSAGES[_lang(language)]


# --------------------------------------------------------------------------- excerpts
def excerpts_from_hits(result: Any) -> list[dict[str, Any]]:
    """Convert a ``RetrievalResult`` into numbered excerpts, dropping unrelated chunks.

    Retrieval's only rejection rule is ``MIN_CHUNK_SCORE``: chunks below it are clearly
    unrelated. Everything else is passed on so answerability can be judged separately.
    """
    excerpts: list[dict[str, Any]] = []
    for hit in getattr(result, "hits", []) or []:
        if float(hit.confidence) < MIN_CHUNK_SCORE:
            continue
        chunk = hit.chunk
        excerpts.append(
            {
                "index": len(excerpts) + 1,
                "rank": int(hit.rank),
                "chunk_id": chunk.chunk_id,
                "policy_key": chunk.policy_key,
                "policy_title": chunk.policy_title,
                "section_id": chunk.section_id,
                "section_title": chunk.section_title,
                "lang": chunk.lang,
                "version": chunk.version,
                "effective_from": chunk.effective_from.isoformat(),
                "synthetic": chunk.synthetic,
                "source_path": chunk.source_path,
                "text": chunk.text,
                "score": round(float(hit.score), 6),
                "confidence": round(float(hit.confidence), 6),
            }
        )
    return excerpts


def excerpt_from_chunk(chunk: Any, *, index: int = 1) -> dict[str, Any]:
    """Single numbered excerpt for the closed hybrid templates (metadata lookup, no E5)."""
    return {
        "index": index,
        "rank": 1,
        "chunk_id": chunk.chunk_id,
        "policy_key": chunk.policy_key,
        "policy_title": chunk.policy_title,
        "section_id": chunk.section_id,
        "section_title": chunk.section_title,
        "lang": chunk.lang,
        "version": chunk.version,
        "effective_from": chunk.effective_from.isoformat(),
        "synthetic": chunk.synthetic,
        "source_path": chunk.source_path,
        "text": chunk.text,
        "score": 1.0,
        "confidence": 1.0,
    }


# --------------------------------------------------------------------------- citations / quotes
def _chunk_lines(text: str) -> list[str]:
    """Non-empty lines of a chunk with markdown bullet markers removed (still substrings)."""
    out: list[str] = []
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        stripped = line.lstrip("-*•").strip()
        out.append(stripped or line)
    return out


def _pick_quote(excerpt: dict[str, Any], *, question: str, body: str, index: int) -> str:
    """Deterministically choose a supporting quote that is an exact substring of the chunk."""
    lines = _chunk_lines(str(excerpt.get("text") or ""))
    if not lines:
        return ""
    context_tokens: set[str] = set(content_tokens(question))
    for line in body.splitlines():
        if f"[{index}]" in line:
            context_tokens.update(content_tokens(_CITATION_RE.sub(" ", line)))
    if not context_tokens:
        return lines[0]
    best_line = lines[0]
    best_score = -1
    for line in lines:
        overlap = len(context_tokens & set(tokenize(line)))
        if overlap > best_score:
            best_score = overlap
            best_line = line
    return best_line


def build_sources(body: str, excerpts: Iterable[dict[str, Any]], question: str = "") -> list[dict[str, Any]]:
    """Structured ``sources`` for the cited excerpt indices in ``body``."""
    by_index = {int(ex["index"]): ex for ex in excerpts}
    sources: list[dict[str, Any]] = []
    for idx in cited_indices(body):
        ex = by_index.get(idx)
        if ex is None:
            continue
        quote = _pick_quote(ex, question=question, body=body, index=idx)
        sources.append(
            {
                "index": idx,
                "chunk_id": ex["chunk_id"],
                "policy_key": ex["policy_key"],
                "policy_title": ex["policy_title"],
                "section_id": ex["section_id"],
                "section_title": ex["section_title"],
                "lang": ex["lang"],
                "version": ex["version"],
                "effective_from": ex["effective_from"],
                "synthetic": bool(ex.get("synthetic", True)),
                "source_path": ex.get("source_path", ""),
                "quote": quote,
                "score": ex.get("score"),
                "confidence": ex.get("confidence"),
            }
        )
    return sources


def render_sources_block(sources: Iterable[dict[str, Any]], language: str) -> str:
    """The system-appended Sources/References list shown under a policy answer."""
    items = list(sources)
    if not items:
        return ""
    lang = _lang(language)
    lines = ["**منابع**" if lang == "fa" else "**Sources**", ""]
    for src in items:
        loc = f"{src['policy_title']} › {src['section_title']} ({src['lang']}, v{src['version']})"
        lines.append(f"- [{src['index']}] `{src['chunk_id']}` — {loc}: «{src['quote']}»")
    return "\n".join(lines)


def with_sources(body: str, sources: list[dict[str, Any]], language: str) -> str:
    block = render_sources_block(sources, language)
    return f"{body.rstrip()}\n\n{block}" if block else body.rstrip()


# --------------------------------------------------------------------------- offline extractor
def _select_lines(question: str, text: str, *, max_lines: int = 3) -> list[str]:
    wanted = set(content_tokens(question))
    lines = _chunk_lines(text)
    scored: list[tuple[int, int, str]] = []
    for pos, line in enumerate(lines):
        overlap = len(wanted & set(tokenize(line)))
        if overlap > 0:
            scored.append((-overlap, pos, line))
    if not scored:
        return lines[:1]
    chosen = sorted(scored[:max_lines], key=lambda item: item[1])
    return [line for _, _, line in chosen]


def _best_offline_excerpt(
    question: str, excerpts: list[dict[str, Any]], lang: str
) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    """Return the best same-language excerpt that passes the conservative lexical guard."""
    wanted = set(content_tokens(question))
    same_lang = [ex for ex in excerpts if _lang(ex.get("lang")) == lang]
    best: tuple[float, int, int, dict[str, Any]] | None = None
    for ex in same_lang:
        haystack = (
            f"{ex.get('policy_title', '')}\n{ex.get('section_title', '')}\n{ex.get('text', '')}"
        )
        coverage, matched, total = lexical_coverage(question, haystack)
        if coverage < OFFLINE_MIN_LEXICAL_COVERAGE or matched < OFFLINE_MIN_MATCHED_TOKENS:
            continue
        candidate = (coverage, matched, -int(ex.get("index") or 0), ex)
        if best is None or candidate[:3] > best[:3]:
            best = candidate
    if best is None:
        max_cov = 0.0
        max_matched = 0
        for ex in same_lang:
            haystack = (
                f"{ex.get('policy_title', '')}\n{ex.get('section_title', '')}\n{ex.get('text', '')}"
            )
            cov, matched, _ = lexical_coverage(question, haystack)
            if cov > max_cov or (cov == max_cov and matched > max_matched):
                max_cov, max_matched = cov, matched
        meta = {
            "coverage": round(max_cov, 3),
            "matched_tokens": max_matched,
            "question_tokens": len(wanted),
            "same_language_excerpts": len(same_lang),
            "threshold": OFFLINE_MIN_LEXICAL_COVERAGE,
            "min_matched_tokens": OFFLINE_MIN_MATCHED_TOKENS,
        }
        return None, meta
    cov, matched, _, ex = best
    meta = {
        "coverage": round(cov, 3),
        "matched_tokens": matched,
        "question_tokens": len(wanted),
        "same_language_excerpts": len(same_lang),
        "threshold": OFFLINE_MIN_LEXICAL_COVERAGE,
        "min_matched_tokens": OFFLINE_MIN_MATCHED_TOKENS,
    }
    return ex, meta


def answer_policy_offline(question: str, language: str, excerpts: list[dict[str, Any]]) -> dict[str, Any]:
    """Conservative deterministic answer from a single same-language retrieved chunk."""
    lang = _lang(language)
    if not excerpts:
        return {
            "answerable": False,
            "body": NOT_FOUND_MESSAGES[lang],
            "answer": NOT_FOUND_MESSAGES[lang],
            "sources": [],
            "used_chunks": [],
            "reason": "no_relevant_chunks",
            "coverage": 0.0,
            "matched_tokens": 0,
        }
    selected, guard = _best_offline_excerpt(question, excerpts, lang)
    if selected is None:
        return {
            "answerable": False,
            "body": NOT_FOUND_MESSAGES[lang],
            "answer": NOT_FOUND_MESSAGES[lang],
            "sources": [],
            "used_chunks": [],
            "reason": "offline_lexical_guard",
            **guard,
        }
    lines = _select_lines(question, str(selected.get("text") or ""))
    if not lines:
        return {
            "answerable": False,
            "body": NOT_FOUND_MESSAGES[lang],
            "answer": NOT_FOUND_MESSAGES[lang],
            "sources": [],
            "used_chunks": [],
            "reason": "empty_chunk",
            **guard,
        }
    idx = int(selected["index"])
    intro = (
        "بر اساس اسناد سیاست‌های TechStore:"
        if lang == "fa"
        else "Based on the TechStore policy documents:"
    )
    bullets = "\n".join(f"- {line} [{idx}]" for line in lines)
    body = f"{intro}\n\n{bullets}"
    sources = build_sources(body, [selected], question)
    return {
        "answerable": True,
        "body": body,
        "answer": with_sources(body, sources, lang),
        "sources": sources,
        "used_chunks": sorted({src["chunk_id"] for src in sources}),
        "reason": "offline_extractive",
        **guard,
    }


# --------------------------------------------------------------------------- LLM mode
def _llm_answer_policy(
    question: str, language: str, excerpts: list[dict[str, Any]], usage: UsageTracker
) -> dict[str, Any]:
    lang = _lang(language)
    data = llm_json(
        POLICY_SYSTEM,
        render_policy_user(question, excerpts, lang),
        usage,
        max_output_tokens=900,
    )
    raw_answerable = data.get("answerable")
    answerable = raw_answerable is True or str(raw_answerable).strip().lower() in (
        "true", "yes", "1",
    )
    note = str(data.get("reason") or "").strip()[:240]
    if not answerable:
        return {
            "ok": True,
            "answerable": False,
            "body": NOT_FOUND_MESSAGES[lang],
            "answer": NOT_FOUND_MESSAGES[lang],
            "sources": [],
            "used_chunks": [],
            "reason": "llm_not_answerable",
            "llm_reason": note,
        }
    body = str(data.get("answer") or "").strip()
    if not body:
        return {"ok": False, "error": "llm_empty_answer"}
    cited = verify_policy_answer(body, excerpts)
    if cited["status"] != "verified":
        return {"ok": False, "error": "citation_check_failed", "verification": cited, "draft": body}
    sources = build_sources(body, excerpts, question)
    if not sources:
        return {"ok": False, "error": "no_valid_citations", "verification": cited}
    quote_check = verify_sources(sources, excerpts)
    if quote_check["status"] != "verified":
        return {"ok": False, "error": "source_quote_check_failed", "verification": quote_check}
    valid_ids = {str(ex["chunk_id"]) for ex in excerpts}
    claimed = [str(x) for x in (data.get("used_chunks") or []) if str(x)]
    if any(chunk_id not in valid_ids for chunk_id in claimed):
        return {"ok": False, "error": "unknown_chunk_id_in_used_chunks"}
    return {
        "ok": True,
        "answerable": True,
        "body": body,
        "answer": with_sources(body, sources, lang),
        "sources": sources,
        "used_chunks": sorted({src["chunk_id"] for src in sources}),
        "reason": "llm_verified",
        "llm_reason": note,
        "verification": cited,
    }


def answer_policy(
    question: str,
    language: str,
    excerpts: list[dict[str, Any]],
    usage: UsageTracker | None = None,
) -> dict[str, Any]:
    """Answer a policy question from numbered excerpts (LLM when configured, offline otherwise)."""
    lang = _lang(language)
    if not excerpts:
        return {
            "answer": NOT_FOUND_MESSAGES[lang],
            "body": NOT_FOUND_MESSAGES[lang],
            "sources": [],
            "answerable": False,
            "used_chunks": [],
            "method": "offline",
            "reason": "no_relevant_chunks",
            "coverage": 0.0,
            "llm_fallback": False,
        }

    if settings.llm_enabled and usage is not None:
        try:
            llm_out = _llm_answer_policy(question, lang, excerpts, usage)
        except LLMError as exc:
            llm_out = {"ok": False, "error": f"llm_error: {str(exc)[:180]}"}
        except Exception as exc:  # defensive: never fail the request on a model reply
            llm_out = {"ok": False, "error": f"llm_reply_error: {type(exc).__name__}"}
        if llm_out.get("ok"):
            return {
                "answer": llm_out["answer"],
                "body": llm_out["body"],
                "sources": llm_out["sources"],
                "answerable": bool(llm_out["answerable"]),
                "used_chunks": llm_out.get("used_chunks", []),
                "method": "llm",
                "reason": llm_out["reason"],
                "llm_reason": llm_out.get("llm_reason", ""),
                "llm_fallback": False,
            }
        fallback = answer_policy_offline(question, lang, excerpts)
        return {
            **fallback,
            "method": "offline_fallback",
            "llm_fallback": True,
            "fallback_reason": str(llm_out.get("error") or "llm_unusable"),
            "verification": llm_out.get("verification"),
        }

    out = answer_policy_offline(question, lang, excerpts)
    return {**out, "method": "offline", "llm_fallback": False}
