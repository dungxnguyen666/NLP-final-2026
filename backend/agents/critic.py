"""Critic & Persona Auditor agent interface (TV2)."""

from __future__ import annotations

from collections.abc import Sequence

from ..llm_client import StructuredLLMClient
from ..schemas import CurriculumSpec, Issue, LessonPlan, RetrievedContext, ReviewResult


def review_lesson_plan(
    plan: LessonPlan,
    spec: CurriculumSpec,
    context: RetrievedContext,
    hard_issues: Sequence[Issue],
    *,
    llm: StructuredLLMClient | None = None,
) -> ReviewResult:
    """Audit the full lesson plan from 4 perspectives without overwriting the plan."""
    raise NotImplementedError("TV2 (feat/agents-graph) implements review_lesson_plan.")
