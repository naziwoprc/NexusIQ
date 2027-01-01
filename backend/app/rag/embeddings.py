"""Local multilingual sentence embeddings for policy retrieval.

The model runs on CPU with no API key. Callers must supply real E5 prefixes:
``query: `` for questions and ``passage: `` for indexed policy chunks.
"""
from __future__ import annotations

import os
from collections.abc import Sequence

import numpy as np

MODEL_NAME = "intfloat/multilingual-e5-small"
# Pinned Hugging Face commit so evaluation, CI and production load identical weights.
MODEL_REVISION = os.environ.get(
    "RAG_EMBEDDING_REVISION", "614241f622f53c4eeff9890bdc4f31cfecc418b3"
)
MODEL_DIM = 384
QUERY_PREFIX = "query: "
PASSAGE_PREFIX = "passage: "


class EmbeddingUnavailableError(RuntimeError):
    """Raised when the local embedding runtime or model cannot be loaded."""


def format_query(text: str) -> str:
    return QUERY_PREFIX + (text or "")


def format_passage(text: str) -> str:
    return PASSAGE_PREFIX + (text or "")


class E5Embedder:
    """Thin wrapper around sentence-transformers with E5 prefix enforcement."""

    def __init__(
        self,
        model_name: str = MODEL_NAME,
        *,
        revision: str | None = None,
        model: object | None = None,
        batch_size: int = 16,
    ) -> None:
        self.model_name = model_name
        self.revision = revision or MODEL_REVISION
        self.batch_size = batch_size
        self._model = model

    def _get_model(self):
        if self._model is not None:
            return self._model
        try:
            from sentence_transformers import SentenceTransformer
        except Exception as exc:  # pragma: no cover - exercised only without optional deps
            raise EmbeddingUnavailableError(
                "sentence-transformers is not installed; install backend/requirements-rag.txt "
                "to enable the local multilingual embedding retriever."
            ) from exc
        try:
            self._model = SentenceTransformer(
                self.model_name,
                revision=self.revision,
                device="cpu",
            )
        except Exception as exc:  # pragma: no cover - network/cache failure path
            raise EmbeddingUnavailableError(
                f"could not load local embedding model {self.model_name!r} at revision {self.revision!r}: {exc}"
            ) from exc
        return self._model

    def _encode(self, texts: Sequence[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, MODEL_DIM), dtype=np.float32)
        model = self._get_model()
        vectors = model.encode(
            list(texts),
            batch_size=self.batch_size,
            show_progress_bar=False,
            convert_to_numpy=True,
            normalize_embeddings=True,
        )
        arr = np.asarray(vectors, dtype=np.float32)
        if arr.ndim == 1:
            arr = arr.reshape(1, -1)
        # Normalise again so fake/custom models and edge cases still yield unit vectors.
        norms = np.linalg.norm(arr, axis=1, keepdims=True)
        return arr / np.maximum(norms, 1e-12)

    def embed_passages(self, texts: Sequence[str]) -> np.ndarray:
        return self._encode([format_passage(text) for text in texts])

    def embed_query(self, text: str) -> np.ndarray:
        vectors = self._encode([format_query(text)])
        return vectors[0]


def embedder_info(embedder: E5Embedder | None = None) -> dict[str, object]:
    if embedder is None:
        embedder = E5Embedder()
    return {
        "model_name": embedder.model_name,
        "revision": embedder.revision,
        "dimension": MODEL_DIM,
        "query_prefix": QUERY_PREFIX,
        "passage_prefix": PASSAGE_PREFIX,
        "device": "cpu",
    }
