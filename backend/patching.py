"""Activity-level edits and surgical patch merging (TV2 interface + demo handler)."""

from __future__ import annotations

from uuid import uuid4

from .schemas import ActivityPatch, LessonPlan, PlanPatch


def merge_allowed_fields(plan: LessonPlan, patch: ActivityPatch | PlanPatch) -> LessonPlan:
    """Apply validated surgical patches strictly to allowed activity_id and fields."""
    raise NotImplementedError("TV2 (feat/agents-graph) implements merge_allowed_fields.")


def edit_activity(plan: LessonPlan, activity_id: str, patch: ActivityPatch) -> LessonPlan:
    """Curated demo activity editor used by PATCH /api/plans/{plan_id}/activities/{activity_id}."""
    if not any(activity.id == activity_id for activity in plan.activities):
        raise KeyError(activity_id)
    if patch.description is None:
        raise ValueError("Demo activity edit requires a non-empty description.")
    activities = [
        activity.model_copy(update={"description": patch.description})
        if activity.id == activity_id
        else activity
        for activity in plan.activities
    ]
    return plan.model_copy(update={"id": uuid4().hex, "parent_id": plan.id, "activities": activities})
