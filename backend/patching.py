"""Activity-level edits with field and activity ID checks."""

from uuid import uuid4

from .schemas import ActivityPatch, LessonPlan


def edit_activity(plan: LessonPlan, activity_id: str, patch: ActivityPatch) -> LessonPlan:
    if not any(activity.id == activity_id for activity in plan.activities):
        raise KeyError(activity_id)
    activities = [
        activity.model_copy(update={"description": patch.description})
        if activity.id == activity_id else activity
        for activity in plan.activities
    ]
    return plan.model_copy(update={"id": uuid4().hex, "parent_id": plan.id, "activities": activities})
