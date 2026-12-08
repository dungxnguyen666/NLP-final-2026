"""Deterministic non-LLM lesson-plan validators (TV3 interface)."""

from __future__ import annotations

from .schemas import CurriculumSpec, Issue, LessonPlan, RetrievedContext


def run_validators(
    plan: LessonPlan,
    spec: CurriculumSpec | None = None,
    context: RetrievedContext | None = None,
) -> list[Issue]:
    """Run hard validators (schema, time, profile, objective, citation, scope, math)."""
    raise NotImplementedError("TV3 (feat/validators-math) implements run_validators.")
