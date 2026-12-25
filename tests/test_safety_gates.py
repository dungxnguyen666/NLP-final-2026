"""Regression tests for answer leaks, personal data, review status and honest offline/manual plans."""

from __future__ import annotations

import io
import json

import pymupdf
import pytest
from docx import Document
from fastapi.testclient import TestClient

from backend import bloom, exporter
from backend.api import app
from backend.graph import build_demo_plan
from backend.ingest import DEFAULT_CHUNKS_PATH, DEFAULT_SYLLABUS_PATH, load_chunks, load_syllabus
from backend.privacy import find_personal_data
from backend.quality_gate import decide_review_status, math_coverage_note, unchecked_answers_warning
from backend.schemas import (
    BloomAssessmentItem,
    ClassroomProfile,
    Issue,
    LessonPlan,
    MathVerificationResult,
    ReviewResult,
)
from backend.student_safety import find_answer_leaks, student_safe_plan
from backend.validators import run_validators
from tests.fixtures.mock_llm_client import FIXTURES_DIR, confirmed_answers

PROFILE = {
    "duration_min": 45, "class_size": 40, "support_pct": 30, "standard_pct": 50, "extension_pct": 20,
    "equipment": "Bảng lớp", "learning_gap": "Nhầm dấu khi tính đỉnh",
}


@pytest.fixture
def fixture_plan() -> LessonPlan:
    return LessonPlan.model_validate_json((FIXTURES_DIR / "mock_lesson_plan.json").read_text(encoding="utf-8"))


def with_support_tier(plan: LessonPlan, **updates) -> LessonPlan:
    practice = plan.activities[2]
    support, *rest = practice.tiers
    practice = practice.model_copy(update={"tiers": [support.model_copy(update=updates), *rest]})
    return plan.model_copy(update={"activities": [*plan.activities[:2], practice, *plan.activities[3:]]})


def student_tier_hints(plan: LessonPlan) -> list[str]:
    tiers = [tier for activity in student_safe_plan(plan).activities for tier in activity.tiers]
    return next(tier.hints for tier in tiers if tier.tier == "support")


def file_text(plan: LessonPlan, fmt: str, include_answers: bool) -> str:
    raw = exporter.export_plan(plan, fmt=fmt, include_answers=include_answers)
    if fmt == "md":
        return raw
    if fmt == "docx":
        doc = Document(io.BytesIO(raw))
        cells = [cell.text for table in doc.tables for row in table.rows for cell in row.cells]
        return "\n".join([*(paragraph.text for paragraph in doc.paragraphs), *cells])
    with pymupdf.open(stream=raw, filetype="pdf") as pdf:
        return "\n".join(page.get_text() for page in pdf)


# --- Answer leaks ---------------------------------------------------------------------------------


@pytest.mark.parametrize("hint", [
    "Đáp án: I(2; -1).",
    "Kết quả là 7 nhé.",
    r"Thay vào ta được đỉnh $I(2; -1)$.",
])
@pytest.mark.parametrize("fmt", ["md", "docx", "pdf"])
def test_answer_in_a_hint_never_reaches_the_student_file(fixture_plan, hint, fmt):
    plan = with_support_tier(fixture_plan, hints=["Nhớ công thức hoành độ đỉnh.", hint])
    assert any(issue.code == "ANSWER_LEAK_IN_STUDENT_TEXT" for issue in run_validators(plan))

    student = file_text(plan, fmt, include_answers=False)
    assert "Nhớ công thức hoành độ đỉnh" in student
    for secret in ("I(2; -1)", "Kết quả là 7"):
        assert secret not in student


@pytest.mark.parametrize(
    ("hint", "answer"),
    [
        ("Bước 2: Thay vào công thức để tính $C(3,2)=3$.", "Câu 1: C(3,2)=3"),
        ("Chia cho tổng số nhánh $2\\times6=12$.", "n(Ω)=2\\times6=12, nên P(A)=2/12=1/6."),
        ("Áp dụng $C_{3}^{2} = 3$.", "Câu 1: $C_3^2=3$"),
    ],
)
def test_worked_result_from_the_answer_key_is_hidden_from_students(fixture_plan, hint, answer):
    # These numbers are too small for the leak report, but the sheet must not print them.
    plan = with_support_tier(fixture_plan, task="Có bao nhiêu cách chọn?", answer=answer, hints=[hint, "Đọc kỹ đề."])
    assert student_tier_hints(plan) == ["Đọc kỹ đề."]


@pytest.mark.parametrize(
    ("hint", "answer", "task"),
    [
        ("Vẽ đường thẳng $2x+y=4$.", "Đường thẳng $2x+y=4$ đi qua (0;4).", "Vẽ miền nghiệm."),
        ("Giải phương trình $x^2-3x-10=0$.", "$x^2-3x-10=0$ có nghiệm 5 và -2.", "Giải phương trình."),
        ("Nhớ rằng $C(3,2)=3$.", "C(5,2)=10", "Có bao nhiêu cách?"),
        ("Dùng lại $C(3,2)=3$.", "$2\\cdot C(3,2)=6$ vì C(3,2)=3", "Biết C(3,2)=3, tính 2C(3,2)."),
        ("Ở đây $a=2$.", "$a=2>0$ nên parabol quay lên.", "Xét $y=2x^2$."),
    ],
)
def test_equations_and_given_values_stay_in_the_hints(fixture_plan, hint, answer, task):
    assert student_tier_hints(with_support_tier(fixture_plan, task=task, answer=answer, hints=[hint])) == [hint]


def test_leaks_in_shared_core_and_exit_ticket_are_hidden(fixture_plan):
    question = BloomAssessmentItem(
        id="ET1", bloom_level="apply", question="Tìm đỉnh của $y = x^2 - 2x$. Đáp án: A.",
        options=["A. (1; -1)", "B. (0; 0)", "C. (2; 0)", "D. (1; 1)"], answer="A. Vì x = 1.",
    )
    plan = fixture_plan.model_copy(update={
        "exit_ticket": [question], "shared_core_task": "Khảo sát parabol. Đáp số: x = 2.",
    })
    paths = {leak.field_path for leak in find_answer_leaks(plan)}
    assert {"exit_ticket[0].question", "shared_core_task"} <= paths
    safe = student_safe_plan(plan)
    assert safe.exit_ticket[0].question == "Tìm đỉnh của $y = x^2 - 2x$."
    assert safe.shared_core_task == "Khảo sát parabol."
    assert plan.shared_core_task.endswith("x = 2.")


@pytest.mark.parametrize("text", [
    "Kiểm tra lại kết quả: thay x = 2 vào phương trình.",
    "Kết quả là bao nhiêu?",
    "Đáp số: ..........",
    "Nêu công thức tính tung độ đỉnh.",
])
def test_ordinary_hints_are_not_reported_as_leaks(fixture_plan, text):
    plan = with_support_tier(fixture_plan, hints=[text])
    assert find_answer_leaks(plan) == []
    assert student_safe_plan(plan) is plan


def test_offline_plans_of_all_lessons_have_no_leak_and_fit_the_period():
    from backend.api import _build_grounded_plan

    for lesson_id in load_syllabus(DEFAULT_SYLLABUS_PATH):
        for minutes in (45, 90):
            profile = ClassroomProfile(**{**PROFILE, "duration_min": minutes})
            plan = _build_grounded_plan(profile, lesson_id=lesson_id)
            codes = {issue.code for issue in run_validators(plan)}
            assert not codes & {"ANSWER_LEAK_IN_STUDENT_TEXT", "TIME_BUDGET_EXCEEDED", "INSUFFICIENT_BUFFER"}, lesson_id
            assert sum(activity.minutes for activity in plan.activities) + plan.buffer_min == minutes


def test_student_edition_is_the_default_export():
    with TestClient(app) as client:
        plan = client.post("/api/plans", json=PROFILE).json()
        for path in (f"/api/plans/{plan['id']}/markdown", f"/api/plans/{plan['id']}/export?fmt=md"):
            assert "Đáp án dành cho giáo viên" not in client.get(path).text
    assert "Đáp án dành cho giáo viên" not in exporter.export_plan(LessonPlan.model_validate(plan))


# --- Personal data --------------------------------------------------------------------------------


@pytest.mark.parametrize("text", [
    "Em Nguyễn Văn An hay nhầm dấu", "Trần Thị Bích Ngọc yếu phần đồ thị", "liên hệ 0912 345 678",
    "phụ huynh: abc.xyz@gmail.com", "CCCD 001203004567", "+84 912345678",
])
def test_personal_data_is_detected(text):
    assert find_personal_data(text)


@pytest.mark.parametrize("text", [
    "Nhiều em nhầm dấu khi tính đỉnh parabol", "Cao độ ở đỉnh đồ thị", "Dương ấy là số thực", "Trường THPT Nguyễn Văn Cừ",
    "Khảo sát tại TP. Hồ Chí Minh", "Tính 0,912345678 + 1", "Độ dài 0912", "Dùng tam giác Pascal và nhị thức Newton",
])
def test_ordinary_class_descriptions_are_accepted(text):
    assert find_personal_data(text) == []


def test_textbook_and_test_cases_do_not_trigger_the_personal_data_filter():
    texts = [chunk.content_md for chunk in load_chunks(DEFAULT_CHUNKS_PATH)]
    for entry in load_syllabus(DEFAULT_SYLLABUS_PATH).values():
        texts += [entry.title, *entry.common_misconceptions, *entry.prerequisite_concepts]
        texts += [objective.text for objective in entry.objectives]
    cases = (DEFAULT_CHUNKS_PATH.parent / "test_cases.jsonl").read_text(encoding="utf-8").splitlines()
    texts += [json.dumps(json.loads(line), ensure_ascii=False) for line in cases if line.strip()]
    assert [text[:80] for text in texts if find_personal_data(text)] == []


def test_api_rejects_personal_data_everywhere_it_accepts_free_text():
    secret = "Em Nguyễn Văn An, 0912345678"
    with TestClient(app) as client:
        plan = client.post("/api/plans", json=PROFILE).json()
        requests = [
            ("PATCH", f"/api/plans/{plan['id']}/activities/practice", {
                "tiers": [{"tier": "support", "task": "Tính đỉnh.", "hints": [secret], "answer": "(2; -1)"}],
            }),
            ("POST", "/api/plans", {**PROFILE, "learning_gap": secret}),
            ("POST", "/api/plans", {**PROFILE, "natural_request": secret}),
            ("POST", f"/api/plans/{plan['id']}/chat-edit", {"text": secret}),
            ("PATCH", f"/api/plans/{plan['id']}/activities/practice", {"description": secret}),
            ("POST", "/api/qa", {"text": secret}),
            ("POST", "/api/route", {"text": secret}),
            ("POST", "/api/diagnostic/calibrate", {
                "lesson_id": "B16", "low_count": 1, "mid_count": 1, "high_count": 1, "missed_misconceptions": [secret],
            }),
        ]
        for method, path, body in requests:
            response = client.request(method, path, json=body)
            assert response.status_code == 422, path
            assert "thông tin cá nhân" in response.json()["detail"]
            assert "0912345678" not in response.text and "Văn An" not in response.text


def test_lists_from_the_client_are_bounded():
    with TestClient(app) as client:
        assert client.post("/api/plans", json={**PROFILE, "learning_gaps": ["x"] * 50}).status_code == 422
        assert client.post("/api/plans", json={**PROFILE, "learning_gaps": ["x" * 5000]}).status_code == 422


# --- Review status --------------------------------------------------------------------------------


def review(**updates) -> ReviewResult:
    notes = dict.fromkeys(("support", "standard", "extension", "teacher"), "Đã đọc.")
    return ReviewResult(**{"passed": True, "quality_score": 90, "perspective_notes": notes, **updates})


PASS = MathVerificationResult(status="PASS", problem_type="quadratic_vertex")


@pytest.mark.parametrize(("codes", "math_results", "expected"), [
    ([], [PASS], "VERIFIED"),
    ([("minor", "MATH_VERIFICATION_UNSUPPORTED")], [PASS], "VERIFIED"),
    ([], [], "NEEDS_REVIEW"),
    ([("major", "ANSWER_LEAK_IN_STUDENT_TEXT")], [PASS], "NEEDS_REVIEW"),
    ([("major", "SCOPE_KEYWORD_WARNING")], [PASS], "NEEDS_REVIEW"),
    ([("major", "MATH_TASK_SPEC_MISMATCH")], [PASS], "NEEDS_REVIEW"),
    ([("critical", "TIME_BUDGET_EXCEEDED")], [PASS], "NEEDS_REVIEW"),
])
def test_review_status_rule(fixture_plan, codes, math_results, expected):
    issues = [Issue(severity=severity, code=code, evidence="e", suggestion="s") for severity, code in codes]
    reviewed = review(answer_checks=confirmed_answers(fixture_plan))
    assert decide_review_status(fixture_plan, issues, reviewed, math_results) == expected


def test_one_unconfirmed_answer_is_enough_to_withhold_verified(fixture_plan):
    checks = confirmed_answers(fixture_plan)
    assert unchecked_answers_warning(fixture_plan, review(answer_checks=checks)) == []
    disputed = [*checks[:-1], checks[-1].model_copy(update={"correct": False})]
    for answers in ([], checks[:-1], disputed):
        reviewed = review(answer_checks=answers)
        assert decide_review_status(fixture_plan, [], reviewed, [PASS]) == "NEEDS_REVIEW"
        warning, = unchecked_answers_warning(fixture_plan, reviewed)
        assert warning.startswith("ANSWER_NOT_CHECKED") and checks[-1].id in warning


def test_teacher_file_states_how_much_sympy_checked(fixture_plan):
    note = math_coverage_note(fixture_plan, [PASS])
    assert "1/3" in note and "Exit Ticket" in note
    plan = fixture_plan.model_copy(update={"review_status": "VERIFIED", "warnings": []})
    for fmt in ("md", "docx", "pdf"):
        text = " ".join(file_text(plan, fmt, include_answers=True).split())
        assert "ĐÃ QUA KIỂM ĐỊNH TỰ ĐỘNG" in text
        assert "SymPy đã đối chiếu 1 câu định lượng" in text


def test_draft_file_does_not_claim_it_was_checked():
    plan = build_demo_plan(ClassroomProfile(**PROFILE)).model_copy(update={"warnings": []})
    text = exporter.export_plan(plan, fmt="md", include_answers=True)
    assert "BẢN NHÁP" in text and "chưa qua kiểm định" in text


def test_manual_edit_drops_verified_and_reports_the_new_problem(fixture_plan):
    import backend.api as api_mod

    with TestClient(app) as client:
        client.post("/api/plans", json=PROFILE)
        sid = client.cookies[next(iter(client.cookies.keys()))]
        plan = fixture_plan.model_copy(update={"id": "verified_plan", "review_status": "VERIFIED", "warnings": []})
        api_mod.history.save(sid, plan)

        body = client.patch("/api/plans/verified_plan/activities/practice", json={"minutes": 90}).json()

        assert body["review_status"] == "DRAFT"
        assert any("sửa tay" in warning for warning in body["warnings"])
        assert any("TIME_BUDGET_EXCEEDED" in warning for warning in body["warnings"])
        snapshot = client.get("/api/sessions/snapshots").json()[0]
        assert snapshot["plan"]["id"] == body["id"]
        assert any(issue["code"] == "TIME_BUDGET_EXCEEDED" for issue in snapshot["hard_issues"])
        assert snapshot["patched_activity_ids"] == ["practice"]


# --- Bloom and diagnostic -------------------------------------------------------------------------


def test_every_syllabus_objective_has_a_hand_assigned_bloom_level():
    ids = {objective.id for entry in load_syllabus(DEFAULT_SYLLABUS_PATH).values() for objective in entry.objectives}
    assert set(bloom.OBJECTIVE_BLOOM) == ids
    assert set(bloom.OBJECTIVE_BLOOM.values()) <= set(bloom.BLOOM_METADATA)


def test_bloom_matrix_links_activities_by_objective_id_only(fixture_plan):
    syllabus = load_syllabus(DEFAULT_SYLLABUS_PATH)["B16"]
    first, second = syllabus.objectives[:2]
    activities = [activity.model_copy(update={"objective_ids": []}) for activity in fixture_plan.activities]
    activities[2] = activities[2].model_copy(update={"objective_ids": [first.id]})
    plan = fixture_plan.model_copy(update={"objectives": [first.text, second.text], "activities": activities})

    rows = bloom.build_bloom_matrix(plan)

    assert rows[0]["bloom_level"] == bloom.OBJECTIVE_BLOOM[first.id]
    assert rows[0]["activities_or_tiers"].startswith("HĐ 3") and "Mức A" in rows[0]["activities_or_tiers"]
    assert rows[1]["activities_or_tiers"] == "Chưa có hoạt động nào gắn mục tiêu này"


def test_bloom_endpoint_matches_the_exported_matrix():
    with TestClient(app) as client:
        plan = client.post("/api/plans", json=PROFILE).json()
        data = client.get(f"/api/plans/{plan['id']}/bloom").json()
        assert data["matrix"] == bloom.build_bloom_matrix(LessonPlan.model_validate(plan))
        assert len(data["rubric"]) == 3 and "không phải mức chính thức" in data["note"]
        assert client.get("/api/plans/sample/bloom").status_code == 200
        assert client.get("/api/plans/missing/bloom").status_code == 404


def test_calibration_does_not_claim_levels_the_quiz_cannot_measure():
    with TestClient(app) as client:
        result = client.post("/api/diagnostic/calibrate", json={
            "lesson_id": "B16", "low_count": 5, "mid_count": 10, "high_count": 25,
        }).json()
    assert "4–6" not in result["bloom_readiness_summary"]
    assert "Bloom 1–3" in result["bloom_readiness_summary"]


# --- Math symbols in files ------------------------------------------------------------------------


@pytest.mark.parametrize(("latex", "expected"), [
    (r"$A \cap B = \varnothing$", "A ∩ B = ∅"),
    (r"$\begin{cases} x + y \le 4 \\ x \ge 0 \end{cases}$", "{ x + y ≤ 4; x ≥ 0"),
    (r"$x_1, \ldots, x_n$", "…"),
    (r"$f: x \mapsto 2x$", "↦"),
])
def test_common_grade_10_latex_is_readable_in_docx(latex, expected):
    text = "".join(value for _, value in exporter._tokenize_rich_math(latex))
    assert expected in text
    assert "\\" not in text
