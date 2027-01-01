"""Lazy process-wide access to the selected E5 policy retriever.

Nothing here imports sentence-transformers or loads model weights at module import
time. The optional embedding runtime is only touched when a policy or hybrid question
actually needs retrieval, so the rest of the API starts and works without it.
"""
from __future__ import annotations

import threading
from collections.abc import Sequence
from typing import Any

from app.rag.corpus import PolicyChunk, load_corpus
from app.rag.policy_rules import TOP_K
from app.rag.retrieval import DenseRetriever, RetrievalResult

# Re-entrant: loading the retriever calls get_chunks() while holding the lock.
_lock = threading.RLock()
_retriever: DenseRetriever | None = None
_chunks: list[PolicyChunk] | None = None


def get_chunks() -> list[PolicyChunk]:
    """Load and cache the policy chunks (pure filesystem work, no model needed)."""
    global _chunks
    if _chunks is None:
        with _lock:
            if _chunks is None:
                _chunks = load_corpus()
    return _chunks


def get_retriever() -> DenseRetriever:
    """Return the cached E5 retriever, loading the model on first use.

    May raise ``EmbeddingUnavailableError`` when the optional dependencies or the
    pinned model files are not present; callers must handle that and degrade.
    """
    global _retriever
    if _retriever is None:
        with _lock:
            if _retriever is None:
                _retriever = DenseRetriever(get_chunks())
    return _retriever


def reset_runtime_cache() -> None:
    """Drop the cached retriever/chunks (used by tests and evaluation)."""
    global _retriever, _chunks
    with _lock:
        _retriever = None
        _chunks = None


def retrieve_policy(
    query: str,
    *,
    k: int = TOP_K,
    allowed_langs: Sequence[str] | None = None,
) -> RetrievalResult:
    # Production retrieval is E5 dense embeddings only: no BM25 and no RRF.
    return get_retriever().retrieve(query, k=k, allowed_langs=allowed_langs)


def find_policy_chunk(policy_key: str, section_id: str, *, lang: str | None = None) -> PolicyChunk | None:
    """Metadata lookup used by the two closed hybrid templates."""
    matches = [
        chunk
        for chunk in get_chunks()
        if chunk.policy_key == policy_key and chunk.section_id == section_id
    ]
    if not matches:
        return None
    if lang:
        for chunk in matches:
            if chunk.lang == lang:
                return chunk
        preferred = "fa" if lang == "fa" else "en"
        for chunk in matches:
            if chunk.lang == preferred:
                return chunk
    return sorted(matches, key=lambda chunk: (chunk.lang, chunk.chunk_id))[0]


def chunk_to_dict(chunk: PolicyChunk, **extra: Any) -> dict[str, Any]:
    """Serialisable chunk metadata (used in graph state and payloads)."""
    data: dict[str, Any] = {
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
    }
    data.update(extra)
    return data
