"""Activity-level edits and surgical patch merging."""

from __future__ import annotations

from uuid import uuid4

from .schemas import Activity, ActivityPatch, LessonPlan, PlanPatch

PATCHABLE_ACTIVITY_FIELDS = frozenset(ActivityPatch.model_fields) - {"activity_id"}


def merge_allowed_fields(plan: LessonPlan, patch: ActivityPatch | PlanPatch) -> LessonPlan:
    """Apply a patch atomically and return a new draft version when content changes."""
    if isinstance(patch, PlanPatch):
        if patch.requires_replan:
            raise ValueError("A replan must produce a fresh draft.")
        changes = patch.patches
        pivot_rules = patch.pivot_rules
    else:
        changes = [patch]
        pivot_rules = None

    activities = {activity.id: activity for activity in plan.activities}
    if len(activities) != len(plan.activities):
        raise ValueError("The plan contains duplicate activity IDs.")

    seen_ids: set[str] = set()
    for change in changes:
        target = change.activity_id
        if target is None or target not in activities:
            raise ValueError("Patch targets an unknown or missing activity ID.")
        if target in seen_ids:
            raise ValueError("Patch contains duplicate activity IDs.")
        seen_ids.add(target)

        updates = change.model_dump(include=PATCHABLE_ACTIVITY_FIELDS, exclude_none=True)
        original = activities[target].model_dump()
        activities[target] = Activity.model_validate({**original, **updates})

    ordered_activities = list(activities.values())
    next_pivot_rules = plan.pivot_rules if pivot_rules is None else pivot_rules
    if ordered_activities == plan.activities and next_pivot_rules == plan.pivot_rules:
        return plan

    return plan.model_copy(update={
        "id": uuid4().hex,
        "parent_id": plan.id,
        "version": plan.version + 1,
        "review_status": "DRAFT",
        "activities": ordered_activities,
        "pivot_rules": next_pivot_rules,
    }).model_copy(deep=True)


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
