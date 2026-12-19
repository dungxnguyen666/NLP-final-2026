"""Shared pytest fixtures keeping automated tests strictly offline and deterministic."""

from __future__ import annotations

from pathlib import Path

import pytest

import backend.api as api_mod
from backend.retrieval import configure_default_retriever
from backend.storage import PlanHistory


def pytest_configure(config: pytest.Config) -> None:
    """Register custom markers so optional live_api tests run cleanly with zero warnings."""
    config.addinivalue_line(
        "markers",
        "live_api: optional tests requiring live external API keys (e.g. OPENAI_API_KEY / EMBEDDING_API_KEY)",
    )


@pytest.fixture(autouse=True)
def _default_offline_embedding_backend(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    """Keep offline tests isolated from live OpenAI/Groq API settings and production SQLite."""
    monkeypatch.setenv("EMBEDDING_BACKEND", "deterministic")
    monkeypatch.setenv("LLM_API_KEY", "")
    monkeypatch.setenv("LLM_MODEL", "")
    monkeypatch.setenv("JUDGE_LLM_API_KEY", "")
    test_history = PlanHistory(tmp_path / "test_api_storage.sqlite3")
    monkeypatch.setattr(api_mod, "history", test_history)
    configure_default_retriever(None)
    try:
        yield
    finally:
        configure_default_retriever(None)
        test_history.close()
