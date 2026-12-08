"""Lesson & Scaffolding Designer agent interface (TV2)."""

from __future__ import annotations

from collections.abc import Sequence

from ..llm_client import StructuredLLMClient
from ..schemas import (
    ClassroomProfile,
    CurriculumSpec,
    Issue,
    LessonPlan,
    PlanPatch,
    RetrievedContext,
    ReviewResult,
)


def draft_lesson_plan(
    spec: CurriculumSpec,
    context: RetrievedContext,
    profile: ClassroomProfile,
    *,
    llm: StructuredLLMClient | None = None,
) -> LessonPlan:
    """Generate a Shared Core + Tiered Scaffolding (A/B/C) LessonPlan from CurriculumSpec."""
    raise NotImplementedError("TV2 (feat/agents-graph) implements draft_lesson_plan.")


def patch_lesson_plan(
    plan: LessonPlan,
    review: ReviewResult,
    hard_issues: Sequence[Issue],
    *,
    llm: StructuredLLMClient | None = None,
) -> PlanPatch:
    """Generate a surgical patch restricted to flagged activity_id/fields."""
    raise NotImplementedError("TV2 (feat/agents-graph) implements patch_lesson_plan.")
