"""Bilingual text normalisation and tokenisation for policy retrieval."""
from __future__ import annotations

import re

_DIGIT_MAP = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
_TOKEN_RE = re.compile(r"[a-z0-9\u0600-\u06FF]+")


def normalize_text(text: str) -> str:
    """Normalise Persian/Arabic variants, digits, punctuation and whitespace."""
    t = (text or "").translate(_DIGIT_MAP)
    t = t.replace("\u200c", " ").replace("\u200f", " ").replace("\u200e", " ")
    t = t.replace("ي", "ی").replace("ك", "ک").replace("ة", "ه").replace("ۀ", "ه")
    t = t.replace("«", " ").replace("»", " ").replace("؟", "?").replace("،", ",").replace("؛", ";")
    t = re.sub(r"\s+", " ", t)
    return t.strip()


def tokenize(text: str) -> list[str]:
    """Lowercased Unicode word tokens shared by BM25 and queries."""
    return _TOKEN_RE.findall(normalize_text(text).lower())
