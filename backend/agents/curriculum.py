"""Curriculum Architect agent interface (TV2)."""

from __future__ import annotations

from collections.abc import Sequence

from ..llm_client import StructuredLLMClient
from ..schemas import ClassroomProfile, CurriculumSpec, RetrievedContext, SyllabusObjective


def build_curriculum_spec(
    context: RetrievedContext,
    profile: ClassroomProfile,
    confirmed_objectives: Sequence[SyllabusObjective],
    *,
    llm: StructuredLLMClient | None = None,
) -> CurriculumSpec:
    """Lock lesson objectives, scope, prerequisites, and time budget into CurriculumSpec."""
    raise NotImplementedError("TV2 (feat/agents-graph) implements build_curriculum_spec.")
