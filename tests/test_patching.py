import pytest
from pydantic import ValidationError

from backend.patching import merge_allowed_fields
from backend.schemas import ActivityPatch, LessonPlan, PlanPatch
from tests.fixtures.mock_llm_client import FIXTURES_DIR


@pytest.fixture
def plan():
    return LessonPlan.model_validate_json((FIXTURES_DIR / "mock_lesson_plan.json").read_text(encoding="utf-8"))


def test_multi_activity_patch_preserves_order_and_creates_a_draft(plan):
    updated = merge_allowed_fields(plan, PlanPatch(
        patches=[
            ActivityPatch(activity_id="practice", description="Thêm gợi ý."),
            ActivityPatch(activity_id="warmup", minutes=6),
        ],
        pivot_rules=["Bổ sung hướng dẫn điều phối."],
    ))

    assert updated.activities[2].description == "Thêm gợi ý."
    assert updated.activities[0].minutes == 6
    assert updated.activities[1] == plan.activities[1]
    assert [activity.id for activity in updated.activities] == [activity.id for activity in plan.activities]
    assert updated.pivot_rules == ["Bổ sung hướng dẫn điều phối."]
    assert updated.parent_id == plan.id and updated.id != plan.id
    assert updated.version == plan.version + 1 and updated.review_status == "DRAFT"
    assert updated.profile == plan.profile and updated.objectives == plan.objectives
    updated.activities[1].title = "Bản mới"
    assert plan.activities[1].title != "Bản mới"


@pytest.mark.parametrize("target", [None, "unknown", "practice"])
def test_invalid_target_rolls_back_all_edits(plan, target):
    original = plan.model_dump()
    patch = PlanPatch(patches=[
        ActivityPatch(activity_id="practice", minutes=16),
        ActivityPatch(activity_id=target, minutes=10),
    ])
    with pytest.raises(ValueError, match="activity ID"):
        merge_allowed_fields(plan, patch)
    assert plan.model_dump() == original


def test_single_patch_validates_nested_models_and_preserves_omitted_fields(plan):
    original = plan.activities[2]
    updated = merge_allowed_fields(plan, ActivityPatch(
        activity_id="practice", description=None, tiers=original.tiers[:1],
    ))
    assert updated.activities[2].description == original.description
    assert updated.activities[2].tiers == original.tiers[:1]


@pytest.mark.parametrize(("schema", "payload"), [
    (ActivityPatch, {"activity_id": "practice", "minutes": 15, "title": "Outside scope"}),
    (PlanPatch, {"activities": []}),
])
def test_patch_schema_rejects_uneditable_fields(schema, payload):
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        schema.model_validate(payload)


def test_noop_and_replan_are_not_applied_as_new_patch_versions(plan):
    assert merge_allowed_fields(plan, PlanPatch()) is plan
    assert merge_allowed_fields(plan, ActivityPatch(activity_id="warmup", minutes=plan.activities[0].minutes)) is plan
    with pytest.raises(ValueError, match="fresh draft"):
        merge_allowed_fields(plan, PlanPatch(requires_replan=True))
