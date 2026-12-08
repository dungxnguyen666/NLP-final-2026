"""Lesson-scoped retrieval and prerequisite context (TV1 interface)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from .schemas import ClassroomProfile, LessonSyllabus, RetrievedContext


def resolve_allowed_lessons(
    syllabus: Mapping[str, LessonSyllabus],
    lesson_id: str,
    teaching_order: Sequence[str] | None = None,
) -> list[str]:
    """Return lesson IDs allowed for background retrieval without leaking future lessons."""
    raise NotImplementedError("TV1 (feat/data-rag) implements resolve_allowed_lessons.")


def retrieve_context(
    lesson_id: str,
    profile: ClassroomProfile | None = None,
    *,
    token_budget: int = 4000,
) -> RetrievedContext:
    """Retrieve two-tier scoped textbook context (full lesson + background dense search)."""
    raise NotImplementedError("TV1 (feat/data-rag) implements retrieve_context.")
