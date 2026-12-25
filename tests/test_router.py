import json
from contextlib import closing

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.api import app, sample
from backend.llm_client import LLMClient, LLMSettings
from backend.router import RequestRouter
from backend.schemas import RoutingRequest


@pytest.mark.parametrize("mode,text,action,activity_id", [
    ("qa", "Soạn giáo án mới", "qa", None),
    ("create", "Sửa bài cũ", "create", None),
    ("free", "Hãy soạn giáo án cho bài 16", "create", None),
    ("free", "Tại sao đỉnh của parabol nằm ở đó?", "qa", None),
    ("free", "Thêm gợi ý ở phần luyện tập phân hóa", "edit_activity", "practice"),
    ("edit", "Sửa hoạt động warmup", "edit_activity", "warmup"),
    ("edit", "Đổi thời lượng tiết học lên 60 phút", "replan", None),
    ("free", "Đổi lớp thành 35 học sinh", "replan", None),
    ("edit", "Đổi sang bài 17 và bổ sung phần khởi động", "replan", None),
    ("edit", "Đổi mục tiêu ở phần khởi động", "replan", None),
    ("edit", "Sửa khởi động và luyện tập phân hóa", "clarify", None),
])
def test_deterministic_routing(mode, text, action, activity_id):
    decision = RequestRouter().route(RoutingRequest(mode=mode, text=text), sample)
    assert (decision.action, decision.activity_id) == (action, activity_id)


@pytest.mark.parametrize("changed", [
    {"lesson_id": "B17"},
    {"objectives": ["Mục tiêu mới"]},
    {"profile": sample.profile.model_copy(update={"duration_min": 60})},
    {"profile": sample.profile.model_copy(update={"class_size": 35})},
])
def test_global_changes_take_precedence_over_a_local_target(changed):
    decision = RequestRouter().route(RoutingRequest(mode="edit", activity_id="practice", **changed), sample)
    assert decision.action == "replan"
    assert decision.activity_id is None


def test_free_chat_does_not_override_a_structured_profile_change():
    request = RoutingRequest(
        mode="free",
        text="Giải thích đỉnh parabol ở phần luyện tập",
        profile=sample.profile.model_copy(update={"class_size": 35}),
    )
    assert RequestRouter().route(request, sample).action == "replan"


def test_explicit_target_validated_and_edit_without_plan_is_ambiguous():
    router = RequestRouter()
    request = RoutingRequest(mode="edit", activity_id="practice")
    assert router.route(request, sample).action == "edit_activity"
    assert router.route(request).action == "clarify"
    assert router.route(RoutingRequest(mode="edit", activity_id="unknown"), sample).action == "clarify"
    assert router.route(RoutingRequest(mode="edit", activity_id="practice", profile=sample.profile), sample).action == "edit_activity"


def test_llm_only_classifies_free_chat_and_its_target_is_validated():
    replies = iter(["not-in-plan", "practice"])
    calls = []

    def send(request):
        calls.append(request)
        data = json.loads(request.content)
        supplied = json.loads(data["messages"][1]["content"])
        assert supplied["activities"][2]["id"] == "practice"
        return httpx.Response(200, json={
            "choices": [{"message": {"content": json.dumps({
                "action": "edit_activity", "activity_id": next(replies),
            })}}],
        })

    with closing(LLMClient(
        LLMSettings(model="fake", api_key="key"), transport=httpx.MockTransport(send),
    )) as llm:
        router = RequestRouter(llm)
        assert router.route(RoutingRequest(mode="qa", text="Soạn giáo án")).action == "qa"
        assert router.route(RoutingRequest(text="Hãy soạn giáo án"), sample).action == "create"
        assert not calls
        assert router.route(RoutingRequest(text="Cho tôi bản khác"), sample).action == "clarify"
        assert router.route(RoutingRequest(text="Có thể trực quan hơn không?"), sample).activity_id == "practice"
        assert len(calls) == 2


def test_unavailable_llm_leaves_ambiguous_requests_safe():
    with closing(LLMClient(
        LLMSettings(model="fake", api_key="key", max_retries=0),
        transport=httpx.MockTransport(lambda _: httpx.Response(503)),
    )) as llm:
        decision = RequestRouter(llm).route(RoutingRequest(text="Có thể trực quan hơn không?"), sample)
    assert decision.action == "clarify"
    assert decision.activity_id is None


def test_api_route_respects_session_and_keeps_existing_demo_flows(monkeypatch):
    monkeypatch.setattr(LLMSettings, "from_env", classmethod(lambda cls: None))
    with TestClient(app) as owner, TestClient(app) as other:
        created = owner.post("/api/plans", json=sample.profile.model_dump())
        assert created.status_code == 201
        plan_id = created.json()["id"]
        payload = {"mode": "edit", "plan_id": plan_id, "text": "Thêm gợi ý ở phần luyện tập phân hóa"}
        assert owner.post("/api/route", json=payload).json()["activity_id"] == "practice"
        assert other.post("/api/route", json=payload).status_code == 404
        assert other.post("/api/route", json={**payload, "mode": "qa"}).json()["action"] == "qa"
        assert owner.post("/api/route", json={**payload, "activity_id": "practice", "lesson_id": "B17"}).json()["action"] == "replan"
        revised = owner.patch(f"/api/plans/{plan_id}/activities/practice", json={"description": "Hoạt động mới"})
        assert revised.status_code == 200
        assert revised.json()["activities"][2]["description"] == "Hoạt động mới"
        assert owner.post("/api/qa", json={"text": "Đỉnh parabol"}).status_code == 200


def test_week3_tier_hint_and_la_gi_question_routing():
    from backend.schemas import LessonPlan
    from tests.fixtures.mock_llm_client import FIXTURES_DIR

    rich_plan = LessonPlan.model_validate_json((FIXTURES_DIR / "mock_lesson_plan.json").read_text(encoding="utf-8"))
    router = RequestRouter()

    edit_decision = router.route(
        RoutingRequest(mode="free", text="Thêm ví dụ trực quan cho nhóm cơ bản"),
        rich_plan,
    )
    assert edit_decision.action == "edit_activity"
    assert edit_decision.activity_id == "practice"

    qa_decision = router.route(
        RoutingRequest(mode="free", text="Hàm số bậc hai là gì?"),
        rich_plan,
    )
    assert qa_decision.action == "qa"
    assert qa_decision.activity_id is None


def test_router_matches_vietnamese_phase_stems_on_llm_generated_plans():
    from backend.schemas import Activity, LessonPlan
    from tests.fixtures.mock_llm_client import FIXTURES_DIR

    base = LessonPlan.model_validate_json((FIXTURES_DIR / "mock_lesson_plan.json").read_text(encoding="utf-8"))
    llm_plan = base.model_copy(update={
        "activities": [
            Activity(id="act01_intro", phase="Khởi động & ôn tập", title="Mở đầu bài học", minutes=10),
            Activity(id="act02_practice", phase="Luyện tập và củng cố", title="Giải bài tập", minutes=25),
        ]
    })
    router = RequestRouter()

    intro_edit = router.route(RoutingRequest(mode="edit", text="Sửa phần khởi động thêm ví dụ"), llm_plan)
    assert intro_edit.action == "edit_activity"
    assert intro_edit.activity_id == "act01_intro"

    practice_edit = router.route(RoutingRequest(mode="edit", text="Chỉnh phần luyện tập ngắn lại"), llm_plan)
    assert practice_edit.action == "edit_activity"
    assert practice_edit.activity_id == "act02_practice"

@pytest.mark.parametrize("text,action,position", [
    ("phần hoạt động 3 sản phẩm phải ghi chi tiết hơn", "edit_activity", 3),
    ("phần 3. hoạt động 3 sản phẩm phải ghi chi tiết hơn", "edit_activity", 3),
    ("HĐ2 thêm ví dụ thực tế", "edit_activity", 2),
    ("Mức A: thêm một gợi ý", "edit_activity", 3),
    ("Kéo dài hoạt động 3 phút", "clarify", None),
    ("Sửa hoạt động 1 và hoạt động 3", "clarify", None),
    ("Sửa hoạt động 9", "clarify", None),
])
def test_an_edit_finds_the_activity_by_its_number_in_the_plan(text, action, position):
    from backend.schemas import LessonPlan
    from tests.fixtures.mock_llm_client import FIXTURES_DIR

    plan = LessonPlan.model_validate_json((FIXTURES_DIR / "mock_lesson_plan.json").read_text(encoding="utf-8"))
    decision = RequestRouter().route(RoutingRequest(mode="edit", text=text), plan)
    assert decision.action == action
    assert decision.activity_id == (plan.activities[position - 1].id if position else None)
