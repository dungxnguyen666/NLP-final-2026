"""Activity-level edits and surgical patch merging."""

from __future__ import annotations

from collections.abc import Sequence
from uuid import uuid4

from .schemas import Activity, ActivityPatch, BloomAssessmentItem, Issue, LessonPlan, PlanPatch

PATCHABLE_ACTIVITY_FIELDS = frozenset(ActivityPatch.model_fields) - {"activity_id"}
INVALID_CITATION_CODES = frozenset({"CITATION_NOT_FOUND", "CITATION_OUT_OF_SCOPE"})


def drop_invalid_citations(
    plan: LessonPlan,
    issues: Sequence[Issue],
    valid_chunk_ids: set[str],
) -> tuple[LessonPlan, list[str]]:
    """Remove citations the validators rejected. Never substitutes another source for them."""
    if not any(issue.code in INVALID_CITATION_CODES for issue in issues):
        return plan, []
    removed: list[str] = []

    def keep(chunk_ids: Sequence[str]) -> list[str]:
        removed.extend(cid for cid in chunk_ids if cid not in valid_chunk_ids)
        return [cid for cid in chunk_ids if cid in valid_chunk_ids]

    cleaned = plan.model_copy(update={
        "source_chunk_ids": keep(plan.source_chunk_ids),
        "activities": [
            activity.model_copy(update={
                "source_chunk_ids": keep(activity.source_chunk_ids),
                "tiers": [
                    tier.model_copy(update={"source_chunk_ids": keep(tier.source_chunk_ids)})
                    for tier in activity.tiers
                ],
            })
            for activity in plan.activities
        ],
        "exit_ticket": [
            item.model_copy(update={"source_chunk_ids": keep(item.source_chunk_ids)}) for item in plan.exit_ticket
        ],
    })
    removed = list(dict.fromkeys(removed))
    if not removed:
        return plan, []
    return cleaned.model_copy(update={
        "id": uuid4().hex,
        "parent_id": plan.id,
        "version": plan.version + 1,
        "review_status": "DRAFT",
        "warnings": [*plan.warnings, f"Đã gỡ mã nguồn SGK không hợp lệ: {', '.join(removed)}."],
    }, deep=True), removed


def _replace_exit_items(
    current: Sequence[BloomAssessmentItem], replacements: Sequence[BloomAssessmentItem],
) -> list[BloomAssessmentItem]:
    by_id = {item.id: item for item in replacements}
    if len(by_id) != len(replacements):
        raise ValueError("Patch contains duplicate exit-ticket IDs.")
    if not by_id.keys() <= {item.id for item in current}:
        raise ValueError("Patch targets an unknown exit-ticket question.")
    return [by_id.get(item.id, item) for item in current]


def merge_allowed_fields(plan: LessonPlan, patch: ActivityPatch | PlanPatch) -> LessonPlan:
    """Apply a patch atomically and return a new draft version when content changes."""
    if isinstance(patch, PlanPatch):
        if patch.requires_replan:
            raise ValueError("A replan must produce a fresh draft.")
        changes = patch.patches
        plan_updates: dict[str, object] = {
            "exit_ticket": _replace_exit_items(plan.exit_ticket, patch.exit_ticket or []),
            "answer": plan.answer if patch.answer is None else patch.answer,
            "pivot_rules": plan.pivot_rules if patch.pivot_rules is None else patch.pivot_rules,
        }
    else:
        changes = [patch]
        plan_updates = {}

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
    if ordered_activities == plan.activities and all(
        getattr(plan, field) == value for field, value in plan_updates.items()
    ):
        return plan

    return plan.model_copy(update={
        "id": uuid4().hex,
        "parent_id": plan.id,
        "version": plan.version + 1,
        "review_status": "DRAFT",
        "activities": ordered_activities,
        **plan_updates,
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
