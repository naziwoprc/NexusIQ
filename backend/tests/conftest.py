"""Make the backend package importable no matter where pytest is launched from,
and pin the deterministic offline engine while the test suite runs."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


@pytest.fixture(autouse=True, scope="session")
def _force_offline_engine():
    """The suite asserts the deterministic offline behaviour (0 tokens, method == "offline"),
    so ignore any LLM key configured in the environment (e.g. Docker Compose) while testing.
    LLM-mode plumbing is covered separately in tests/test_llm_mode.py without network calls."""
    from app.config import settings

    original = settings.llm_api_key
    settings.llm_api_key = None
    yield
    settings.llm_api_key = original
