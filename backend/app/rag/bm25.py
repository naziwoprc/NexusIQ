"""Small deterministic BM25 index (no external search dependency)."""
from __future__ import annotations

import math
from collections import Counter
from collections.abc import Sequence


class BM25Index:
    def __init__(self, documents: Sequence[Sequence[str]], *, k1: float = 1.5, b: float = 0.75) -> None:
        self.documents = [list(doc) for doc in documents]
        self.k1 = k1
        self.b = b
        self.n = len(self.documents)
        self.doc_lengths = [len(doc) for doc in self.documents]
        self.avgdl = (sum(self.doc_lengths) / self.n) if self.n else 0.0
        self.term_freqs = [Counter(doc) for doc in self.documents]
        self.doc_freq: Counter[str] = Counter()
        for doc in self.documents:
            self.doc_freq.update(set(doc))
        self.idf: dict[str, float] = {}
        for term, df in self.doc_freq.items():
            self.idf[term] = math.log(1.0 + (self.n - df + 0.5) / (df + 0.5))
        self.default_idf = math.log(1.0 + (self.n + 0.5) / 0.5) if self.n else 0.0

    def idf_for(self, term: str) -> float:
        return self.idf.get(term, self.default_idf)

    def idf_sum(self, query_tokens: Sequence[str]) -> float:
        return sum(self.idf_for(token) for token in query_tokens)

    def scores(self, query_tokens: Sequence[str]) -> list[float]:
        if not self.n or not query_tokens:
            return [0.0] * self.n
        scores = [0.0] * self.n
        for idx in range(self.n):
            dl = self.doc_lengths[idx]
            norm = self.k1 * (1.0 - self.b + self.b * (dl / self.avgdl if self.avgdl else 0.0))
            tf_map = self.term_freqs[idx]
            total = 0.0
            for token in query_tokens:
                tf = tf_map.get(token, 0)
                if not tf:
                    continue
                total += self.idf_for(token) * (tf * (self.k1 + 1.0)) / (tf + norm)
            scores[idx] = total
        return scores

    def ranked(
        self,
        query_tokens: Sequence[str],
        *,
        allowed_indices: set[int] | None = None,
    ) -> list[tuple[int, float]]:
        scores = self.scores(query_tokens)
        items = [
            (idx, score)
            for idx, score in enumerate(scores)
            if score > 0.0 and (allowed_indices is None or idx in allowed_indices)
        ]
        items.sort(key=lambda item: (-item[1], item[0]))
        return items
