"""BM25, local multilingual embedding and RRF hybrid retrievers over policy chunks."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol, Sequence

import numpy as np

from app.rag.bm25 import BM25Index
from app.rag.corpus import PolicyChunk
from app.rag.embeddings import E5Embedder
from app.rag.text import tokenize

DEFAULT_RRF_K = 60


@dataclass(frozen=True)
class RetrievalHit:
    chunk: PolicyChunk
    rank: int
    score: float
    confidence: float
    bm25_score: float | None = None
    dense_score: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "rank": self.rank,
            "chunk_id": self.chunk.chunk_id,
            "policy_key": self.chunk.policy_key,
            "lang": self.chunk.lang,
            "section_id": self.chunk.section_id,
            "section_title": self.chunk.section_title,
            "score": round(float(self.score), 6),
            "confidence": round(float(self.confidence), 6),
            "bm25_score": None if self.bm25_score is None else round(float(self.bm25_score), 6),
            "dense_score": None if self.dense_score is None else round(float(self.dense_score), 6),
        }


@dataclass(frozen=True)
class RetrievalResult:
    method: str
    hits: list[RetrievalHit]
    confidence: float

    @property
    def top(self) -> RetrievalHit | None:
        return self.hits[0] if self.hits else None


class Retriever(Protocol):
    method: str

    def retrieve(
        self,
        query: str,
        k: int = 4,
        *,
        allowed_langs: Sequence[str] | None = None,
    ) -> RetrievalResult: ...


def _language_filter(chunks: Sequence[PolicyChunk], allowed_langs: Sequence[str] | None) -> set[int] | None:
    if allowed_langs is None:
        return None
    allowed = {lang.lower() for lang in allowed_langs}
    return {idx for idx, chunk in enumerate(chunks) if chunk.lang in allowed}


def _bm25_document_text(chunk: PolicyChunk) -> str:
    return f"{chunk.policy_title} {chunk.section_title} {chunk.text}"


class BM25Retriever:
    method = "bm25"

    def __init__(self, chunks: Sequence[PolicyChunk], *, k1: float = 1.5, b: float = 0.75) -> None:
        self.chunks = list(chunks)
        self._index = BM25Index(
            [tokenize(_bm25_document_text(chunk)) for chunk in self.chunks],
            k1=k1,
            b=b,
        )

    def retrieve(
        self,
        query: str,
        k: int = 4,
        *,
        allowed_langs: Sequence[str] | None = None,
    ) -> RetrievalResult:
        query_tokens = tokenize(query)
        allowed = _language_filter(self.chunks, allowed_langs)
        if allowed is not None and not allowed:
            return RetrievalResult(method=self.method, hits=[], confidence=0.0)
        denom = self._index.idf_sum(query_tokens)
        ranked = self._index.ranked(query_tokens, allowed_indices=allowed)
        hits: list[RetrievalHit] = []
        for rank, (idx, raw_score) in enumerate(ranked[: max(0, k)], start=1):
            confidence = min(1.0, raw_score / denom) if denom > 0 else 0.0
            hits.append(
                RetrievalHit(
                    chunk=self.chunks[idx],
                    rank=rank,
                    score=raw_score,
                    confidence=confidence,
                    bm25_score=raw_score,
                )
            )
        return RetrievalResult(method=self.method, hits=hits, confidence=hits[0].confidence if hits else 0.0)


class DenseRetriever:
    method = "embedding"

    def __init__(self, chunks: Sequence[PolicyChunk], embedder: E5Embedder | None = None) -> None:
        self.chunks = list(chunks)
        self.embedder = embedder or E5Embedder()
        self._matrix = self.embedder.embed_passages([chunk.embedding_text for chunk in self.chunks])

    def retrieve(
        self,
        query: str,
        k: int = 4,
        *,
        allowed_langs: Sequence[str] | None = None,
    ) -> RetrievalResult:
        allowed = _language_filter(self.chunks, allowed_langs)
        indices = list(range(len(self.chunks))) if allowed is None else sorted(allowed)
        if not indices:
            return RetrievalResult(method=self.method, hits=[], confidence=0.0)
        query_vec = self.embedder.embed_query(query)
        scores = self._matrix @ query_vec
        ranked = sorted(indices, key=lambda idx: (-float(scores[idx]), idx))
        hits: list[RetrievalHit] = []
        for rank, idx in enumerate(ranked[: max(0, k)], start=1):
            score = float(scores[idx])
            hits.append(
                RetrievalHit(
                    chunk=self.chunks[idx],
                    rank=rank,
                    score=score,
                    confidence=score,
                    dense_score=score,
                )
            )
        return RetrievalResult(method=self.method, hits=hits, confidence=hits[0].confidence if hits else 0.0)


class HybridRetriever:
    method = "hybrid"

    def __init__(
        self,
        chunks: Sequence[PolicyChunk],
        bm25: BM25Retriever,
        dense: DenseRetriever,
        *,
        rrf_k: int = DEFAULT_RRF_K,
    ) -> None:
        self.chunks = list(chunks)
        self.bm25 = bm25
        self.dense = dense
        self.rrf_k = rrf_k

    def retrieve(
        self,
        query: str,
        k: int = 4,
        *,
        allowed_langs: Sequence[str] | None = None,
    ) -> RetrievalResult:
        if not self.chunks or k <= 0:
            return RetrievalResult(method=self.method, hits=[], confidence=0.0)
        # Fetch complete per-method rankings for RRF; the corpus is small.
        pool_size = len(self.chunks)
        bm25_hits = self.bm25.retrieve(query, k=pool_size, allowed_langs=allowed_langs).hits
        dense_hits = self.dense.retrieve(query, k=pool_size, allowed_langs=allowed_langs).hits
        bm25_by_id = {hit.chunk.chunk_id: hit for hit in bm25_hits}
        dense_by_id = {hit.chunk.chunk_id: hit for hit in dense_hits}
        chunk_by_id = {chunk.chunk_id: chunk for chunk in self.chunks}

        rrf_scores: dict[str, float] = {}
        for hit in bm25_hits:
            rrf_scores[hit.chunk.chunk_id] = rrf_scores.get(hit.chunk.chunk_id, 0.0) + 1.0 / (self.rrf_k + hit.rank)
        for hit in dense_hits:
            rrf_scores[hit.chunk.chunk_id] = rrf_scores.get(hit.chunk.chunk_id, 0.0) + 1.0 / (self.rrf_k + hit.rank)

        def sort_key(chunk_id: str) -> tuple[float, float, float, str]:
            dense_score = dense_by_id[chunk_id].dense_score if chunk_id in dense_by_id else 0.0
            bm25_score = bm25_by_id[chunk_id].bm25_score if chunk_id in bm25_by_id else 0.0
            return (
                -rrf_scores[chunk_id],
                -(dense_score or 0.0),
                -(bm25_score or 0.0),
                chunk_id,
            )

        ranked_ids = sorted(rrf_scores, key=sort_key)
        hits: list[RetrievalHit] = []
        for rank, chunk_id in enumerate(ranked_ids[: max(0, k)], start=1):
            bm25_hit = bm25_by_id.get(chunk_id)
            dense_hit = dense_by_id.get(chunk_id)
            bm25_conf = bm25_hit.confidence if bm25_hit else 0.0
            dense_conf = (dense_hit.confidence if dense_hit else 0.0)
            confidence = 0.5 * bm25_conf + 0.5 * dense_conf
            hits.append(
                RetrievalHit(
                    chunk=chunk_by_id[chunk_id],
                    rank=rank,
                    score=rrf_scores[chunk_id],
                    confidence=confidence,
                    bm25_score=bm25_hit.bm25_score if bm25_hit else None,
                    dense_score=dense_hit.dense_score if dense_hit else None,
                )
            )
        return RetrievalResult(method=self.method, hits=hits, confidence=hits[0].confidence if hits else 0.0)


def build_retrievers(
    chunks: Sequence[PolicyChunk],
    *,
    embedder: E5Embedder | None = None,
) -> dict[str, Retriever]:
    bm25 = BM25Retriever(chunks)
    dense = DenseRetriever(chunks, embedder)
    return {
        "bm25": bm25,
        "embedding": dense,
        "hybrid": HybridRetriever(chunks, bm25, dense),
    }
