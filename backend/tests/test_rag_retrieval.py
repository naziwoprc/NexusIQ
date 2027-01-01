from __future__ import annotations

import math

import numpy as np
import pytest

from app.rag.bm25 import BM25Index
from app.rag.corpus import PolicyChunk, _split_text, load_corpus
from app.rag.embeddings import PASSAGE_PREFIX, QUERY_PREFIX, E5Embedder
from app.rag.retrieval import BM25Retriever, DenseRetriever, HybridRetriever
from evaluation.run_rag_retrieval_eval import _roc_auc, _ranking_metrics, choose_threshold


class FakeEncodeModel:
    """Small deterministic model used to verify prefixes and retriever plumbing."""

    DIM = 6
    WORDS = {
        "shipping": 0, "delivery": 0, "ارسال": 0, "تحویل": 0, "free": 0, "رایگان": 0,
        "return": 1, "returns": 1, "بازگشت": 1, "بازپرداخت": 1,
        "refund": 2, "refunds": 2, "reimbursement": 2, "بازپرداخت": 2,
        "warranty": 3, "گارانتی": 3, "coverage": 3,
        "cancel": 4, "cancellation": 4, "لغو": 4,
    }

    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def encode(self, texts, **kwargs):
        self.calls.append(list(texts))
        vectors = []
        for text in texts:
            vec = np.zeros(self.DIM, dtype=np.float32)
            lowered = text.lower()
            for word, idx in self.WORDS.items():
                if word in lowered:
                    vec[idx] += 1.0
            if not vec.any():
                vec[-1] = 1.0
            vectors.append(vec / max(float(np.linalg.norm(vec)), 1e-12))
        return np.asarray(vectors, dtype=np.float32)


@pytest.fixture(scope="module")
def chunks() -> list[PolicyChunk]:
    return load_corpus()


def test_corpus_has_five_bilingual_synthetic_policies(chunks: list[PolicyChunk]) -> None:
    assert len({chunk.policy_key for chunk in chunks}) == 5
    assert {chunk.lang for chunk in chunks} == {"en", "fa"}
    assert len({chunk.source_path for chunk in chunks}) == 10
    assert all(chunk.synthetic for chunk in chunks)
    assert len({chunk.chunk_id for chunk in chunks}) == len(chunks) > 30

    for policy_key in {chunk.policy_key for chunk in chunks}:
        english = {c.section_id for c in chunks if c.policy_key == policy_key and c.lang == "en"}
        persian = {c.section_id for c in chunks if c.policy_key == policy_key and c.lang == "fa"}
        assert english == persian


def test_split_text_splits_long_sections_with_overlap() -> None:
    text = " ".join(f"word{i}" for i in range(60))
    parts = _split_text(text, max_words=20, overlap_words=4)
    assert len(parts) > 1
    assert "word0" in parts[0]
    assert "word59" in parts[-1]


def test_bm25_rank_and_cross_lingual_limitation(chunks: list[PolicyChunk]) -> None:
    retriever = BM25Retriever(chunks)
    result = retriever.retrieve("How many calendar days do customers have to return an item after delivery?", k=4)
    assert result.hits
    assert result.hits[0].chunk.policy_key == "returns"
    assert result.hits[0].chunk.section_id == "return-window"
    assert result.hits[0].chunk.lang == "en"
    assert result.confidence > 0

    cross = retriever.retrieve("شرایط بازگشت کالا چیست؟", k=4, allowed_langs=["en"])
    assert cross.hits == []
    assert cross.confidence == 0.0


def test_bm25_index_ranks_exact_term_first() -> None:
    index = BM25Index([["shipping", "cost"], ["return", "window"], ["warranty", "period"]])
    ranked = index.ranked(["warranty"])
    assert ranked and ranked[0][0] == 2


def test_e5_embedder_enforces_query_and_passage_prefixes() -> None:
    fake = FakeEncodeModel()
    embedder = E5Embedder(model=fake)
    passages = embedder.embed_passages(["policy text", "second policy"])
    query = embedder.embed_query("question text")

    assert fake.calls == [[PASSAGE_PREFIX + "policy text", PASSAGE_PREFIX + "second policy"], [QUERY_PREFIX + "question text"]]
    assert passages.shape == (2, FakeEncodeModel.DIM)
    assert query.shape == (FakeEncodeModel.DIM,)
    assert np.allclose(np.linalg.norm(passages, axis=1), 1.0)
    assert math.isclose(float(np.linalg.norm(query)), 1.0, rel_tol=1e-5)


def test_dense_and_hybrid_retrieval_respect_language_filter(chunks: list[PolicyChunk]) -> None:
    embedder = E5Embedder(model=FakeEncodeModel())
    dense = DenseRetriever(chunks, embedder=embedder)
    bm25 = BM25Retriever(chunks)
    hybrid = HybridRetriever(chunks, bm25, dense)

    dense_result = dense.retrieve("shipping cost", k=5, allowed_langs=["fa"])
    assert dense_result.hits
    assert all(hit.chunk.lang == "fa" for hit in dense_result.hits)
    assert all(hit.dense_score is not None for hit in dense_result.hits)

    hybrid_result = hybrid.retrieve("warranty coverage period", k=5)
    assert hybrid_result.hits
    assert hybrid_result.hits[0].score > 0
    assert hybrid_result.hits[0].confidence >= 0


def test_retrieval_metric_helpers() -> None:
    metrics = _ranking_metrics([1, 2, None])
    assert metrics["recall_at_k"] == round(2 / 3, 4)
    assert metrics["mrr"] == round((1 + 0.5) / 3, 4)
    assert metrics["ndcg"] == round((1 + 1 / math.log2(3)) / 3, 4)
    assert _roc_auc([0.9, 0.6], [0.2, 0.4]) == 1.0
    threshold = choose_threshold([0.8, 0.7], [0.2, 0.3])
    assert 0.3 < threshold <= 0.7
