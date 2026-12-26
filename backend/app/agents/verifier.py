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
