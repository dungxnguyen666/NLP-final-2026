"""Exercise the three lesson agents with the B16 fixtures and structured LLM mock."""

import json

import pytest

from backend.agents.critic import review_lesson_plan
from backend.agents.curriculum import build_curriculum_spec
from backend.agents.designer import draft_lesson_plan, patch_lesson_plan
from backend.schemas import (
    ActivityPatch,
    CurriculumSpec,
    Issue,
    LessonPlan,
    LessonSyllabus,
    PlanPatch,
    RetrievedContext,
    ReviewResult,
    TextbookChunk,
)
from tests.fixtures.mock_llm_client import FIXTURES_DIR, MockLLMClient


@pytest.fixture
def lesson_inputs():
    plan = LessonPlan.model_validate_json((FIXTURES_DIR / "mock_lesson_plan.json").read_text(encoding="utf-8"))
    rows = json.loads((FIXTURES_DIR / "mock_syllabus_index.json").read_text(encoding="utf-8"))
    syllabus = next(LessonSyllabus.model_validate(row) for row in rows if row["lesson_id"] == "B16")
    chunks = [
        TextbookChunk.model_validate_json(line)
        for line in (FIXTURES_DIR / "mock_chunks.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    context = RetrievedContext(
        lesson_id="B16",
        current_lesson_chunks=[chunk for chunk in chunks if chunk.lesson_id == "B16"],
        background_chunks=[chunk for chunk in chunks if chunk.lesson_id != "B16"],
        allowed_lesson_ids=["B15", "B16"],
    )
    return plan, syllabus, context


def test_b16_agents_preserve_scope_and_propose_local_repair(lesson_inputs):
    fixture_plan, syllabus, context = lesson_inputs
    llm = MockLLMClient()
    spec = build_curriculum_spec(context, fixture_plan.profile, syllabus.objectives, llm=llm)
    plan = draft_lesson_plan(spec, context, fixture_plan.profile, llm=llm)
    review = review_lesson_plan(plan, spec, context, [], llm=llm)
    patch = patch_lesson_plan(plan, review, [], llm=llm)

    assert [call.schema_name for call in llm.calls] == ["CurriculumSpec", "LessonPlan", "ReviewResult", "PlanPatch"]
    assert all("B17" not in call.user_prompt for call in llm.calls[:3])
    assert spec.confirmed_objectives == syllabus.objectives
    assert plan.review_status == "DRAFT"
    assert plan.version == 0
    assert plan.profile == fixture_plan.profile
    assert review.blocking_count == 1
    assert set(review.perspective_notes) == {"support", "standard", "extension", "teacher"}
    update, = patch.patches
    assert update.activity_id == "practice"
    practice = next(activity for activity in plan.activities if activity.id == "practice")
    assert update.tiers[1:] == practice.tiers[1:]
    assert update.tiers[0].hints == [*practice.tiers[0].hints, "Đổi dấu: -(-4) = 4."]


def test_curriculum_cannot_replace_confirmed_inputs(lesson_inputs):
    plan, syllabus, context = lesson_inputs
    llm = MockLLMClient([CurriculumSpec(
        lesson_id="B17", title="Bản đề xuất", duration_min=90, buffer_min=1,
        allowed_chunk_ids=["T2_B17_DEF01"], time_allocation={"practice": 20},
    )])

    spec = build_curriculum_spec(context, plan.profile, syllabus.objectives[:1], llm=llm)

    assert spec.lesson_id == context.lesson_id
    assert spec.confirmed_objectives == syllabus.objectives[:1]
    assert spec.duration_min == 45
    assert spec.buffer_min == 5
    assert "T2_B17_DEF01" not in spec.allowed_chunk_ids


def test_curriculum_fits_an_over_budget_allocation_to_the_locked_duration(lesson_inputs):
    plan, syllabus, context = lesson_inputs
    llm = MockLLMClient([CurriculumSpec(
        lesson_id="B16", title="Hàm số bậc hai", duration_min=45, buffer_min=5,
        time_allocation={"warmup": 5, "theory": 15, "practice": 30},
    )])

    spec = build_curriculum_spec(context, plan.profile, syllabus.objectives, llm=llm)

    assert spec.time_allocation == {"warmup": 4, "theory": 12, "practice": 24}
    assert sum(spec.time_allocation.values()) + spec.buffer_min == plan.profile.duration_min


def test_draft_rejects_out_of_scope_citations(lesson_inputs):
    plan, syllabus, context = lesson_inputs
    spec = build_curriculum_spec(context, plan.profile, syllabus.objectives, llm=MockLLMClient())
    bad_plan = plan.model_copy(update={"source_chunk_ids": ["T2_B17_DEF01"]})

    with pytest.raises(ValueError, match="outside the curriculum scope"):
        draft_lesson_plan(spec, context, plan.profile, llm=MockLLMClient([bad_plan]))


def test_critic_keeps_hard_errors_blocking(lesson_inputs):
    plan, syllabus, context = lesson_inputs
    spec = build_curriculum_spec(context, plan.profile, syllabus.objectives, llm=MockLLMClient())
    issue = Issue(severity="critical", code="TIME", evidence="Vượt thời lượng", suggestion="Giảm thời lượng")
    review = ReviewResult(
        passed=True,
        perspective_notes=dict.fromkeys(("support", "standard", "extension", "teacher"), "Đã đánh giá"),
    )

    result = review_lesson_plan(plan, spec, context, [issue], llm=MockLLMClient([review]))

    assert not result.passed
    assert result.blocking_count == 1


def test_patch_rejects_changes_to_unflagged_nested_fields(lesson_inputs):
    plan, _, _ = lesson_inputs
    review = ReviewResult.model_validate_json((FIXTURES_DIR / "mock_review_result.json").read_text(encoding="utf-8"))
    practice = next(activity for activity in plan.activities if activity.id == "practice")
    support, *other_tiers = practice.tiers
    changed_support = support.model_copy(update={"hints": ["Gợi ý mới"], "answer": "Đáp án khác"})
    bad_patch = PlanPatch(patches=[ActivityPatch(activity_id="practice", tiers=[changed_support, *other_tiers])])

    with pytest.raises(ValueError, match="unflagged field"):
        patch_lesson_plan(plan, review, [], llm=MockLLMClient([bad_patch]))
