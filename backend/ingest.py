"""Offline textbook ingestion helpers and data loaders (TV1 interface)."""

from __future__ import annotations

from pathlib import Path

from .schemas import LessonSyllabus, TextbookChunk


def load_chunks(path: Path | str) -> list[TextbookChunk]:
    """Load validated textbook chunks from a JSONL file."""
    raise NotImplementedError("TV1 (feat/data-rag) implements load_chunks.")


def load_syllabus(path: Path | str) -> dict[str, LessonSyllabus]:
    """Load validated syllabus entries keyed by lesson_id from JSON."""
    raise NotImplementedError("TV1 (feat/data-rag) implements load_syllabus.")
