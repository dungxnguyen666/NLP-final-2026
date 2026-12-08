import json

import pytest

from backend import graph, ingest, retrieval, validators
from backend.agents.curriculum import build_curriculum_spec
from backend.llm_client import LLMError
from backend.schemas import (
    ActivityPatch,
    GraphState,
    Issue,
    LessonPlan,
    LessonSyllabus,
    PlanPatch,
    RetrievedContext,
    ReviewResult,
    RoutingRequest,
    TextbookChunk,
    VersionSnapshot,
)
from tests.fixtures.mock_llm_client import FIXTURES_DIR, MockLLMClient


@pytest.fixture
def workflow_inputs(monkeypatch):
    plan = LessonPlan.model_validate_json((FIXTURES_DIR / "mock_lesson_plan.json").read_text(encoding="utf-8"))
    entries = json.loads((FIXTURES_DIR / "mock_syllabus_index.json").read_text(encoding="utf-8"))
    syllabus = {entry["lesson_id"]: LessonSyllabus.model_validate(entry) for entry in entries}
    monkeypatch.setattr(ingest, "load_syllabus", lambda _: syllabus)
    chunks = [
        TextbookChunk.model_validate_json(line)
        for line in (FIXTURES_DIR / "mock_chunks.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()
    ]
    context = RetrievedContext(
        lesson_id="B16",
        current_lesson_chunks=[chunk for chunk in chunks if chunk.lesson_id == "B16"],
        background_chunks=[chunk for chunk in chunks if chunk.lesson_id == "B15"],
        allowed_lesson_ids=["B15", "B16"],
    )
    state = GraphState(request=RoutingRequest(mode="create", lesson_id="B16"), profile=plan.profile, context=context)
    spec = build_curriculum_spec(context, plan.profile, syllabus["B16"].objectives, llm=MockLLMClient())
    return state, spec, plan


def audited(score=90):
    return ReviewResult(
        passed=True, quality_score=score,
        perspective_notes=dict.fromkeys(("support", "standard", "extension", "teacher"), "Đã kiểm tra."),
    )


def time_issue(*, local=True):
    return Issue(
        severity="critical", code="TIME", evidence="Vượt thời lượng.", suggestion="Giảm số phút.",
        activity_id="practice" if local else None,
        field_path="activities[2].minutes" if local else "activities",
    )


def install_mocks(monkeypatch, responses, validate):
    llm = MockLLMClient(responses)
    monkeypatch.setattr(graph, "get_llm_client", lambda: llm)
    if validate is not None:
        monkeypatch.setattr(validators, "run_validators", validate)
    return llm


def test_reviews_v2_and_stops_at_first_unblocked_plan(monkeypatch, workflow_inputs):
    state, spec, plan = workflow_inputs
    validated = []

    def validate(candidate, spec, context):
        validated.append(candidate.version)
        return [time_issue()] if candidate.version < 2 else []

    llm = install_mocks(monkeypatch, [
        spec, plan, audited(), PlanPatch(patches=[ActivityPatch(activity_id="practice", minutes=14)]),
        audited(), PlanPatch(patches=[ActivityPatch(activity_id="practice", minutes=13)]), audited(),
    ], validate)
    result = graph.run_graph(state)

    assert validated == [0, 1, 2]
    assert [call.schema_name for call in llm.calls] == [
        "CurriculumSpec", "LessonPlan", "ReviewResult", "PlanPatch", "ReviewResult", "PlanPatch", "ReviewResult",
    ]
    assert result.status == result.plan.review_status == "VERIFIED"
    assert result.attempt == result.plan.version == 2
    assert [item.version for item in result.history] == [0, 1, 2]
    assert result.history[2].plan.parent_id == result.history[1].plan.id
    assert result.history[2].patched_activity_ids == ["practice"]
    assert result.history[2].diff_summary
    assert result.token_usage.total_tokens > 0
    assert state.plan is None and not state.history
    result.plan.activities[2].minutes = 20
    assert result.history[2].plan.activities[2].minutes == 13


def test_clean_draft_exits_without_repair(monkeypatch, workflow_inputs):
    state, spec, plan = workflow_inputs
    llm = install_mocks(monkeypatch, [spec, plan, audited()], lambda *_: [])
    result = graph.run_graph(state)
    assert result.status == "VERIFIED"
    assert result.attempt == 0
    assert [call.schema_name for call in llm.calls] == ["CurriculumSpec", "LessonPlan", "ReviewResult"]


def test_classroom_change_retrieves_again_and_creates_new_version(monkeypatch, workflow_inputs):
    state, spec, previous = workflow_inputs
    new_profile = previous.profile.model_copy(update={"class_size": 35})
    request = RoutingRequest(mode="edit", lesson_id="B16", profile=new_profile)
    state = state.model_copy(update={"plan": previous, "request": request, "spec": spec})
    retrieved = []

    def retrieve(lesson_id, profile):
        retrieved.append((lesson_id, profile))
        return state.context

    monkeypatch.setattr(retrieval, "retrieve_context", retrieve)
    llm = install_mocks(monkeypatch, [spec, previous, audited()], lambda *_: [])
    result = graph.run_graph(state)

    assert retrieved == [("B16", new_profile)]
    assert llm.calls[0].schema_name == "CurriculumSpec"
    assert result.status == "VERIFIED"
    assert result.plan.profile == new_profile
    assert result.plan.parent_id == previous.id and result.plan.version == previous.version + 1
    assert "Giáo án: cập nhật profile" in result.history[0].diff_summary


def test_invalid_patch_falls_back_to_reviewed_draft(monkeypatch, workflow_inputs):
    state, spec, plan = workflow_inputs
    install_mocks(monkeypatch, [
        spec, plan, audited(), PlanPatch(patches=[ActivityPatch(activity_id="review", minutes=5)]),
    ], lambda *_: [time_issue()])
    result = graph.run_graph(state)
    assert result.status == result.plan.review_status == "NEEDS_REVIEW"
    assert result.attempt == 1
    assert result.plan.id == result.history[0].plan.id
    assert len(result.history) == 1
    assert any("WORKFLOW_PATCH" in warning for warning in result.plan.warnings)


def test_global_blocker_redrafts_and_reviews_with_same_scope(monkeypatch, workflow_inputs):
    state, spec, plan = workflow_inputs
    rewritten = plan.model_copy(update={"worksheet": ["Phiếu đã chia lại thời gian."]})
    llm = install_mocks(monkeypatch, [spec, plan, audited(), rewritten, audited()], lambda candidate, *_: (
        [time_issue(local=False)] if candidate.version == 0 else []
    ))
    result = graph.run_graph(state)
    assert result.status == "VERIFIED"
    assert result.attempt == result.plan.version == 1
    assert result.plan.worksheet == rewritten.worksheet
    assert result.plan.parent_id == result.history[0].plan.id
    assert json.loads(llm.calls[3].user_prompt)["repair_issues"][0]["code"] == "TIME"


def test_exhausted_repairs_select_best_reviewed_version(monkeypatch, workflow_inputs):
    state, spec, plan = workflow_inputs
    install_mocks(monkeypatch, [
        spec, plan, audited(95), PlanPatch(patches=[ActivityPatch(activity_id="practice", minutes=14)]),
        audited(80), PlanPatch(patches=[ActivityPatch(activity_id="practice", minutes=13)]), audited(70),
    ], lambda *_: [time_issue()])
    result = graph.run_graph(state)
    assert result.status == "NEEDS_REVIEW"
    assert result.attempt == 2 and len(result.history) == 3
    assert result.plan.version == 0
    assert any("TIME" in warning for warning in result.plan.warnings)


def test_missing_validator_does_not_mark_draft_verified(monkeypatch, workflow_inputs):
    state, spec, plan = workflow_inputs

    def unavailable(*_):
        raise NotImplementedError

    llm = install_mocks(monkeypatch, [spec, plan, audited()], unavailable)
    result = graph.run_graph(state)
    assert result.status == "NEEDS_REVIEW"
    assert result.hard_issues[0].code == "VALIDATOR_UNAVAILABLE"
    assert result.attempt == 0 and llm.calls[-1].schema_name == "ReviewResult"


def test_failed_review_never_selects_unreviewed_candidate(monkeypatch, workflow_inputs):
    state, spec, plan = workflow_inputs
    install_mocks(monkeypatch, [
        spec, plan, audited(), PlanPatch(patches=[ActivityPatch(activity_id="practice", minutes=14)]),
        LLMError("timeout"),
    ], lambda *_: [time_issue()])
    result = graph.run_graph(state)
    assert result.status == "NEEDS_REVIEW"
    assert result.plan.version == 0 and [snapshot.version for snapshot in result.history] == [0]
    assert any("WORKFLOW_REVIEW" in warning for warning in result.plan.warnings)


def test_rank_prioritizes_blockers_then_major_count_then_quality(workflow_inputs):
    _, _, plan = workflow_inputs
    major = time_issue().model_copy(update={"severity": "major"})
    versions = [
        VersionSnapshot(version=0, plan=plan, hard_issues=[time_issue()], review=audited(100)),
        VersionSnapshot(version=1, plan=plan, hard_issues=[major], review=audited(95)),
        VersionSnapshot(version=2, plan=plan, review=audited(80)),
        VersionSnapshot(version=3, plan=plan, review=audited(90)),
        VersionSnapshot(version=4, plan=plan),
    ]
    assert graph.choose_reviewed_version(versions).version == 3
    with pytest.raises(ValueError, match="reviewed"):
        graph.choose_reviewed_version(versions[-1:])
