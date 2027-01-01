"""Verifier: checks where every number in an answer comes from (a source check).

Every number in the answer text must appear in the evidence: executed query rows, facts,
findings and period labels. This is NOT a truth check — a number that exists in the evidence
passes even inside a wrong statement (with evidence "Laptops: -47.4%", the sentence "Monitors
fell 47.4%" passes), and the user's question is deliberately NOT used as a number source
(otherwise "did revenue fall 90%?" would make "Revenue fell 90%" pass).

For the optional LLM narrative the verifier is the safety net: any figure that cannot be
found in the evidence makes the answer fail the check and the deterministic narrative, which
is rendered from the facts, is used instead.
"""
from __future__ import annotations

import json
import re
from typing import Any, Iterable

_NUM_RE = re.compile(r"(?<![\w.])(\d[\d,]*(?:\.\d+)?)")
_CODE_FENCE_RE = re.compile(r"```.*?```", re.DOTALL)
_INLINE_CODE_RE = re.compile(r"`[^`]*`")


def _numbers_in_text(text: str) -> list[tuple[str, float]]:
    out: list[tuple[str, float]] = []
    for m in _NUM_RE.finditer(text):
        raw = m.group(1).rstrip(",")
        if not raw:
            continue
        try:
            out.append((raw, float(raw.replace(",", ""))))
        except ValueError:
            continue
    return out


def _flatten_numbers(obj: Any, acc: list[float]) -> None:
    if isinstance(obj, bool) or obj is None:
        return
    if isinstance(obj, (int, float)):
        acc.append(float(obj))
    elif isinstance(obj, str):
        acc.extend(v for _, v in _numbers_in_text(obj))
    elif isinstance(obj, dict):
        for v in obj.values():
            _flatten_numbers(v, acc)
    elif isinstance(obj, (list, tuple, set)):
        for v in obj:
            _flatten_numbers(v, acc)


class Whitelist:
    def __init__(self, values: Iterable[float]):
        self.values = sorted({abs(float(v)) for v in values if v is not None})

    @classmethod
    def from_objects(cls, *objects: Any) -> "Whitelist":
        acc: list[float] = []
        for o in objects:
            _flatten_numbers(o, acc)
        return cls(acc)

    def contains(self, value: float) -> bool:
        v = abs(value)
        vals = self.values
        # exact / rounding to 0, 1 or 2 decimals within 0.5% relative tolerance
        import bisect

        lo = bisect.bisect_left(vals, v - max(0.6, v * 0.005))
        hi = bisect.bisect_right(vals, v + max(0.6, v * 0.005))
        for e in vals[lo:hi]:
            if abs(v - e) <= 0.005:
                return True
            if abs(round(e, 0) - v) < 0.005 or abs(round(e, 1) - v) < 0.005 or abs(round(e, 2) - v) < 0.005:
                return True
            if e != 0 and abs(v - e) / e <= 0.005:
                return True
        return False


def verify_answer(text: str, evidence_objects: Iterable[Any], *, extra_texts: Iterable[str] = ()) -> dict[str, Any]:
    """Check that every number in ``text`` appears in the evidence objects (source check only)."""
    objs = list(evidence_objects)
    wl = Whitelist.from_objects(*objs)
    extra: list[float] = []
    for t in extra_texts:
        extra.extend(v for _, v in _numbers_in_text(t))
    if extra:
        wl = Whitelist(list(wl.values) + extra)

    body = _CODE_FENCE_RE.sub(" ", text or "")
    body = _INLINE_CODE_RE.sub(" ", body)
    checked = 0
    unverified: list[str] = []
    for raw, value in _numbers_in_text(body):
        checked += 1
        if not wl.contains(value):
            if raw not in unverified:
                unverified.append(raw)
    return {
        "status": "verified" if not unverified else "mismatch",
        "checked": checked,
        "unverified": unverified,
        "unverified_count": len(unverified),
    }


def evidence_for_llm(evidence: dict[str, Any]) -> dict[str, Any]:
    """Compact evidence JSON sent to the LLM synthesizer."""
    return json.loads(json.dumps(evidence, ensure_ascii=False, default=str))


# --------------------------------------------------------------------------- policy citations
_CITATION_RE = re.compile(r"\[(\d{1,2})\]")
_SOURCES_HEADING_RE = re.compile(r"(?im)^\*\*(?:sources|منابع)\*\*\s*$")


def strip_sources_section(text: str) -> str:
    """Return only the answer body (before the system-appended Sources block)."""
    match = _SOURCES_HEADING_RE.search(text or "")
    return (text or "")[: match.start()].rstrip() if match else (text or "").strip()


def cited_indices(text: str) -> list[int]:
    """Unique citation indices in order of first appearance, e.g. ``[2] ... [1]`` -> [2, 1]."""
    seen: list[int] = []
    for match in _CITATION_RE.finditer(text or ""):
        idx = int(match.group(1))
        if idx not in seen:
            seen.append(idx)
    return seen


def verify_policy_answer(
    text: str, excerpts: Iterable[dict[str, Any]], *, check_numbers: bool = True
) -> dict[str, Any]:
    """Source-check a policy answer against the retrieved excerpts.

    This is deliberately separate from answerability: the policy agent (LLM) decides
    whether the excerpts answer the question *before* drafting. This verifier only
    checks that the draft's citation markers point at retrieved excerpts and that every
    number in the draft appears in the excerpts it actually cites. ``check_numbers`` can
    be turned off for hybrid answers, whose warehouse figures are checked against the
    SQL row instead of the policy excerpt.
    """
    body = strip_sources_section(text)
    body = _CODE_FENCE_RE.sub(" ", body)
    body = _INLINE_CODE_RE.sub(" ", body)
    ex_list = list(excerpts)
    by_index = {int(ex["index"]): ex for ex in ex_list}
    cited = cited_indices(body)
    invalid = [idx for idx in cited if idx not in by_index]

    cited_excerpts = [by_index[idx] for idx in cited if idx in by_index]
    checked = 0
    unverified: list[str] = []
    if check_numbers:
        # If the draft cites nothing valid, numbers are checked against all excerpts so the
        # report still shows what was unsupported; missing_citations keeps the status failed.
        number_sources = cited_excerpts if cited_excerpts else ex_list
        body_without_citations = _CITATION_RE.sub(" ", body)
        wl = Whitelist.from_objects([ex.get("text", "") for ex in number_sources])
        for raw, value in _numbers_in_text(body_without_citations):
            checked += 1
            if not wl.contains(value) and raw not in unverified:
                unverified.append(raw)

    missing = not cited
    status = "verified" if (not missing and not invalid and not unverified) else "mismatch"
    return {
        "status": status,
        "checked": checked,
        "unverified": unverified,
        "unverified_count": len(unverified),
        "cited_indices": cited,
        "cited_chunk_ids": [str(ex["chunk_id"]) for ex in cited_excerpts],
        "invalid_citations": invalid,
        "missing_citations": missing,
        "source_check_only": True,
    }


def verify_sources(sources: Iterable[dict[str, Any]], excerpts: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """Check that every source maps to a retrieved excerpt and its quote is a real substring."""
    by_index = {int(ex["index"]): ex for ex in excerpts}
    problems: list[str] = []
    checked = 0
    for src in sources:
        checked += 1
        idx = int(src.get("index") or 0)
        ex = by_index.get(idx)
        if ex is None:
            problems.append(f"source [{idx}] does not match a retrieved excerpt")
            continue
        if str(src.get("chunk_id")) != str(ex.get("chunk_id")):
            problems.append(f"source [{idx}] chunk_id {src.get('chunk_id')!r} != {ex.get('chunk_id')!r}")
        quote = str(src.get("quote") or "").strip()
        if not quote:
            problems.append(f"source [{idx}] has an empty quote")
        elif quote not in str(ex.get("text") or ""):
            problems.append(f"source [{idx}] quote is not in the retrieved chunk text")
    return {
        "status": "verified" if not problems else "mismatch",
        "checked": checked,
        "quote_mismatches": problems,
    }


def verify_hybrid_answer(
    text: str,
    rows: Iterable[dict[str, Any]],
    policy_excerpt: dict[str, Any],
    *,
    extra_texts: Iterable[str] = (),
    sources: Iterable[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Source-check a hybrid answer against the guarded SQL rows and the cited policy excerpt.

    Citation markers must point at the single policy excerpt (numbers in the citation
    check are skipped because warehouse figures come from the SQL row); every figure in
    the body must appear in the SQL row or the cited policy excerpt; and any supplied
    source quotes must be exact substrings of the cited excerpt.
    """
    body = strip_sources_section(text)
    policy_check = verify_policy_answer(body, [policy_excerpt], check_numbers=False)
    body_without_citations = _CITATION_RE.sub(" ", body)
    number_check = verify_answer(
        body_without_citations,
        [list(rows), policy_excerpt.get("text", "")],
        extra_texts=extra_texts,
    )
    quote_check = {"status": "verified", "checked": 0, "quote_mismatches": []}
    if sources is not None:
        quote_check = verify_sources(sources, [policy_excerpt])
    ok = (
        policy_check["status"] == "verified"
        and number_check["status"] == "verified"
        and quote_check["status"] == "verified"
        and not policy_check["missing_citations"]
    )
    return {
        "status": "verified" if ok else "mismatch",
        "checked": number_check["checked"],
        "unverified": number_check["unverified"],
        "unverified_count": number_check["unverified_count"],
        "invalid_citations": policy_check["invalid_citations"],
        "missing_citations": policy_check["missing_citations"],
        "quote_mismatches": quote_check["quote_mismatches"],
        "cited_chunk_ids": policy_check["cited_chunk_ids"],
        "source_check_only": True,
    }
