"""Shared pytest fixtures keeping automated tests strictly offline and deterministic."""

from __future__ import annotations

import pytest

from backend.retrieval import configure_default_retriever


@pytest.fixture(autouse=True)
def _default_offline_embedding_backend(monkeypatch: pytest.MonkeyPatch):
    """Keep offline tests isolated from live OpenAI embedding settings in local .env."""
    monkeypatch.setenv("EMBEDDING_BACKEND", "deterministic")
    configure_default_retriever(None)
    yield
    configure_default_retriever(None)
