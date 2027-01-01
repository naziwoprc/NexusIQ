"""Download only the pinned E5 model files needed for CPU inference.

Usage (from backend/, with backend/requirements-rag.txt installed):
    python scripts/download_rag_model.py

The model revision is pinned in ``app/rag/embeddings.py``. The upstream repository
also ships ONNX and OpenVINO exports (~1.2 GB); they are deliberately excluded because
the app runs the model on CPU with PyTorch only. The required files total ~470 MB.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.rag.embeddings import MODEL_NAME, MODEL_REVISION  # noqa: E402

# The exact files SentenceTransformer needs for Transformer + Pooling + Normalize.
REQUIRED_MODEL_FILES = (
    "config.json",
    "model.safetensors",
    "modules.json",
    "sentence_bert_config.json",
    "tokenizer.json",
    "tokenizer_config.json",
    "special_tokens_map.json",
    "sentencepiece.bpe.model",
    "1_Pooling/config.json",
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Download the pinned E5 model files (no ONNX/OpenVINO).")
    parser.add_argument("--cache-dir", default=None, help="optional Hugging Face cache directory")
    args = parser.parse_args(argv)

    from huggingface_hub import snapshot_download

    path = snapshot_download(
        repo_id=MODEL_NAME,
        revision=MODEL_REVISION,
        allow_patterns=list(REQUIRED_MODEL_FILES),
        cache_dir=args.cache_dir,
    )
    print(f"model: {MODEL_NAME}@{MODEL_REVISION}")
    print(f"path:  {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
