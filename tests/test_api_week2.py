"""Week 2 TV4 API integration tests: syllabus, direct chunk viewer, DOCX export, chat-edit, rollback, QA."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path
from uuid import uuid4

import pymupdf
from docx import Document
import pytest
from fastapi.testclient import TestClient

import backend.api as api_mod
from backend.api import app
from backend.graph import build_demo_plan
from backend.llm_client import LLMError
from backend.schemas import (
    ActivityPatch,
    BloomAssessmentItem,
    ChatAnswer,
    ChatCitation,
    ClassroomProfile,
    ExitTicketPatchReply,
    GraphState,
    IndependentSolutions,
    Issue,
    LessonPlan,
    MathVerificationResult,
    PlanPatch,
    PlanPatchReply,
    ReviewResult,
    RoutingRequest,
    RunMetadata,
    TokenUsage,
    VersionSnapshot,
)
from tests.fixtures.export_text import is_hidden
from tests.fixtures.mock_llm_client import FIXTURES_DIR, MockLLMClient, confirmed_answers, matching_solutions

PROFILE_B = {
    "duration_min": 45,
    "class_size": 40,
    "support_pct": 30,
    "standard_pct": 50,
    "extension_pct": 20,
    "equipment": "Bảng và máy chiếu",
    "learning_gap": "Phân biệt quy tắc cộng và quy tắc nhân",
}


def test_syllabus_and_direct_chunk_source_viewer_endpoints():
    with TestClient(app) as client:
        res = client.get("/api/syllabus")
        assert res.status_code == 200
        entries = res.json()
        assert len(entries) == 22
        lesson_ids = {item["lesson_id"] for item in entries}
        assert {"B01", "B16", "B23", "B24", "B25", "C08_REV", "B27", "C09_REV"}.issubset(lesson_ids)

        chunk_res = client.get("/api/chunks/T2_B24_DEF02")
        assert chunk_res.status_code == 200
        chunk = chunk_res.json()
        assert chunk["chunk_id"] == "T2_B24_DEF02"
        assert chunk["lesson_id"] == "B24"
        assert chunk["printed_page"] == 68
        assert "C_n^k" in chunk["content_md"]

        assert client.get("/api/chunks/DOES_NOT_EXIST").status_code == 404


def test_multi_lesson_plan_creation_and_docx_export_zero_answer_leakage():
    with TestClient(app) as client:
        created = client.post(
            "/api/plans",
            json={
                **PROFILE_B,
                "lesson_id": "B23",
                "natural_request": "Tăng ví dụ thực tế về sơ đồ hình cây.",
            },
        )
        assert created.status_code == 201
        plan = created.json()
        assert plan["lesson_id"] == "B23"
        assert plan["title"] == "Quy tắc đếm"
        assert sum(act["minutes"] for act in plan["activities"]) + plan["buffer_min"] == 45
        assert any("Bản khung offline" in warning for warning in plan["warnings"])
        # Zero future leakage: no B24/B25/B26 chunks inside B23 plan
        assert all("_B24_" not in cid and "_B25_" not in cid for cid in plan["source_chunk_ids"])
        practice = next(act for act in plan["activities"] if act["id"] == "practice")
        assert {t["tier"] for t in practice["tiers"]} == {"support", "standard", "extension"}

        # Teacher DOCX export
        teacher_res = client.get(f"/api/plans/{plan['id']}/export?fmt=docx&include_answers=true")
        assert teacher_res.status_code == 200
        assert "wordprocessingml" in teacher_res.headers["content-type"]
        assert "Toan10_T2_B23_Giao_an_v1.docx" in teacher_res.headers["content-disposition"]
        assert teacher_res.content.startswith(b"PK\x03\x04")
        teacher_doc = Document(io.BytesIO(teacher_res.content))
        teacher_text = "\n".join(p.text for p in teacher_doc.paragraphs)
        assert plan["answer"] in teacher_text

        # Student DOCX export (ZERO answer leakage!)
        student_res = client.get(f"/api/plans/{plan['id']}/export?fmt=docx&include_answers=false")
        assert student_res.status_code == 200
        assert "Toan10_T2_B23_Phieu_hoc_tap_v1.docx" in student_res.headers["content-disposition"]
        with zipfile.ZipFile(io.BytesIO(student_res.content), "r") as zf:
            raw_xml = zf.read("word/document.xml").decode("utf-8")
        assert is_hidden(plan["answer"], raw_xml)
        for tier_task in practice["tiers"]:
            assert is_hidden(tier_task["answer"], raw_xml)
        assert "đáp án" not in raw_xml.lower()

        # PDF Teacher & Student export (P1)
        pdf_teacher = client.get(f"/api/plans/{plan['id']}/export?fmt=pdf&include_answers=true")
        assert pdf_teacher.status_code == 200
        assert pdf_teacher.headers["content-type"].startswith("application/pdf")
        assert "Toan10_T2_B23_Giao_an_v1.pdf" in pdf_teacher.headers["content-disposition"]
        assert pdf_teacher.content.startswith(b"%PDF-")

        pdf_student = client.get(f"/api/plans/{plan['id']}/export?fmt=pdf&include_answers=false")
        assert pdf_student.status_code == 200
        assert pdf_student.headers["content-type"].startswith("application/pdf")
        assert "Toan10_T2_B23_Phieu_hoc_tap_v1.pdf" in pdf_student.headers["content-disposition"]
        assert pdf_student.content.startswith(b"%PDF-")
        pdf_doc = pymupdf.open(stream=pdf_student.content, filetype="pdf")
        try:
            student_pdf_text = "\n".join(page.get_text() for page in pdf_doc)
        finally:
            pdf_doc.close()
        assert is_hidden(plan["answer"], student_pdf_text)
        assert "đáp án" not in student_pdf_text.lower()


def test_chat_edit_local_patch_replan_confirmation_and_sqlite_rollback():
    with TestClient(app) as owner, TestClient(app) as other:
        v1 = owner.post("/api/plans", json={**PROFILE_B, "lesson_id": "B24"}).json()

        # 1. Local surgical edit via natural language
        local_edit = owner.post(
            f"/api/plans/{v1['id']}/chat-edit",
            json={"text": "Thêm ví dụ trực quan phân biệt chỉnh hợp và tổ hợp ở phần luyện tập phân hóa"},
        )
        assert local_edit.status_code == 200
        local_body = local_edit.json()
        assert local_body["action"] == "edit_activity"
        assert local_body["activity_id"] == "practice"
        v2 = local_body["plan"]
        assert v2["version"] == 2
        assert v2["activities"][0] == v1["activities"][0]  # warmup untouched
        assert "phân biệt chỉnh hợp và tổ hợp" in v2["activities"][2]["description"]

        # 2. Global replan requires explicit confirmation first
        replan_ask = owner.post(
            f"/api/plans/{v2['id']}/chat-edit",
            json={"text": "Đổi sang bài khác và thời lượng 90 phút cho cả lớp", "lesson_id": "B25"},
        )
        assert replan_ask.status_code == 200
        ask_body = replan_ask.json()
        assert ask_body["action"] == "replan"
        assert ask_body["requires_confirmation"] is True
        assert ask_body["plan"] is None

        # Confirm replan -> creates v3
        replan_ok = owner.post(
            f"/api/plans/{v2['id']}/chat-edit",
            json={
                "text": "Đổi sang Bài 25 Nhị thức Newton",
                "lesson_id": "B25",
                "confirm_replan": True,
            },
        )
        assert replan_ok.status_code == 200
        v3 = replan_ok.json()["plan"]
        assert v3["version"] == 3
        assert v3["lesson_id"] == "B25"

        # 3. Session snapshots & lineage
        snaps_res = owner.get("/api/sessions/snapshots")
        assert snaps_res.status_code == 200
        snaps = snaps_res.json()
        assert [s["version"] for s in snaps] == [3, 2, 1]
        assert snaps[1]["patched_activity_ids"] == ["practice"]

        lineage_res = owner.get(f"/api/plans/{v3['id']}/versions")
        assert lineage_res.status_code == 200
        assert len(lineage_res.json()) == 3

        # 4. Rollback back to v1 creates immutable v4; other session blocked
        assert other.post(f"/api/plans/{v1['id']}/rollback").status_code == 404
        rb_res = owner.post(f"/api/plans/{v1['id']}/rollback")
        assert rb_res.status_code == 200
        rb_snap = rb_res.json()
        assert rb_snap["version"] == 4
        assert rb_snap["plan"]["lesson_id"] == "B24"
        assert rb_snap["plan"]["activities"][2]["description"] == v1["activities"][2]["description"]
        assert any("Khôi phục" in line for line in rb_snap["diff_summary"])


def test_qa_endpoint_scoped_lesson_citations_and_abstention():
    with TestClient(app) as client:
        res = client.post(
            "/api/qa",
            json={"text": "Công thức tổ hợp chập k của n phần tử là gì?", "lesson_id": "B24"},
        )
        assert res.status_code == 200
        body = res.json()
        assert body["abstained"] is False
        assert len(body["citations"]) >= 1
        assert all(c["lesson_id"] in {"B01", "B02", "B03", "B04", "B12", "B13", "B14", "B15", "B16", "B17", "B18", "B23", "B24"} for c in body["citations"])

        oos = client.post(
            "/api/qa",
            json={"text": "Tính tích phân từ 0 đến 1 của x^2 dx", "lesson_id": "B24"},
        )
        assert oos.status_code == 200
        oos_body = oos.json()
        assert oos_body["abstained"] is True
        assert oos_body["citations"] == []
        assert oos_body["source"] is None


def _make_sample_review(passed: bool = True, blocking: int = 0, score: float = 92.0) -> ReviewResult:
    issues = []
    if not passed:
        issues.append(
            Issue(
                severity="critical",
                source="critic",
                code="MISSING_EXAMPLE",
                activity_id="practice",
                field_path="description",
                evidence="Thiếu ví dụ minh họa cụ thể cho nhóm Hỗ trợ.",
                suggestion="Bổ sung ví dụ mẫu cho nhóm Hỗ trợ.",
            )
        )
    return ReviewResult(
        passed=passed,
        blocking_count=blocking,
        quality_score=score,
        perspective_notes={
            "support": "Rõ bước làm.",
            "standard": "Đúng chuẩn SGK.",
            "extension": "Có câu mở rộng.",
            "teacher": "Phân bổ thời gian hợp lý.",
        },
        issues=issues,
    )


def test_create_plan_uses_run_graph_persists_all_versions_and_run_logs(monkeypatch):
    profile = ClassroomProfile(**PROFILE_B)
    draft_v0 = build_demo_plan(profile).model_copy(update={"id": "graph_v0", "version": 0, "lesson_id": "B16"})
    patched_v1 = draft_v0.model_copy(
        update={
            "id": "graph_v1",
            "parent_id": "graph_v0",
            "version": 1,
            "review_status": "VERIFIED",
        }
    )
    snap0 = VersionSnapshot(
        version=0,
        plan=draft_v0,
        hard_issues=[
            Issue(
                severity="critical",
                source="validator",
                code="TIME_MISMATCH",
                activity_id="practice",
                field_path="minutes",
                evidence="Tổng thời lượng lệch chuẩn.",
                suggestion="Điều chỉnh phút của hoạt động practice.",
            )
        ],
        review=_make_sample_review(passed=False, blocking=1, score=62.0),
    )
    snap1 = VersionSnapshot(
        version=1,
        plan=patched_v1,
        hard_issues=[],
        review=_make_sample_review(passed=True, blocking=0, score=94.0),
        patched_activity_ids=["practice"],
        diff_summary=["Hoạt động practice: đã thay đổi"],
    )
    run_id = uuid4().hex
    meta = RunMetadata(
        run_id=run_id,
        model="openai/gpt-oss-120b",
        dataset_hash="hash123",
        latency_ms=420,
        token_usage=TokenUsage(prompt_tokens=300, completion_tokens=150, total_tokens=450),
    )
    captured_states: list[GraphState] = []

    def fake_run_graph(state: GraphState) -> GraphState:
        captured_states.append(state)
        return state.model_copy(
            update={
                "plan": patched_v1,
                "history": [snap0, snap1],
                "review": snap1.review,
                "status": "VERIFIED",
                "metadata": meta,
                "token_usage": meta.token_usage,
            }
        )

    monkeypatch.setattr(api_mod, "run_graph", fake_run_graph)

    with TestClient(app) as client:
        app.state.llm_client = MockLLMClient()
        res = client.post(
            "/api/plans",
            json={**PROFILE_B, "lesson_id": "B16", "natural_request": "Tăng ví dụ parabol"},
        )
        assert res.status_code == 201
        body = res.json()
        assert body["id"] == "graph_v1"
        assert body["version"] == 2
        assert body["review_status"] == "VERIFIED"

        assert len(captured_states) == 1
        assert captured_states[0].request.lesson_id == "B16"
        assert captured_states[0].request.text == "Tăng ví dụ parabol"

        snaps = client.get("/api/sessions/snapshots").json()
        assert [s["version"] for s in snaps] == [2, 1]
        assert snaps[0]["review"]["quality_score"] == 94.0
        assert snaps[1]["hard_issues"][0]["code"] == "TIME_MISMATCH"

        logs = client.get("/api/sessions/run-logs").json()
        assert len(logs) == 1
        assert logs[0]["run_id"] == run_id
        assert logs[0]["model"] == "openai/gpt-oss-120b"
        assert logs[0]["token_usage"]["total_tokens"] == 450


def test_create_plan_handles_graph_rollback_and_failed_status(monkeypatch):
    profile = ClassroomProfile(**PROFILE_B)
    best_v0 = build_demo_plan(profile).model_copy(
        update={
            "id": "best_v0",
            "version": 0,
            "review_status": "NEEDS_REVIEW",
            "warnings": ["Giáo án chưa qua đầy đủ kiểm định và cần giáo viên rà soát."],
        }
    )
    worse_v1 = best_v0.model_copy(update={"id": "worse_v1", "parent_id": "best_v0", "version": 1})
    snap0 = VersionSnapshot(version=0, plan=best_v0, review=_make_sample_review(passed=False, blocking=1, score=75.0))
    snap1 = VersionSnapshot(version=1, plan=worse_v1, review=_make_sample_review(passed=False, blocking=2, score=50.0))

    mode = {"fail": False}

    def fake_run_graph(state: GraphState) -> GraphState:
        if mode["fail"]:
            return state.model_copy(
                update={
                    "plan": None,
                    "history": [],
                    "status": "FAILED",
                    "hard_issues": [
                        Issue(
                            severity="critical",
                            source="validator",
                            code="WORKFLOW_LLM",
                            evidence="LLM provider rate limit.",
                            suggestion="Thử lại sau vài giây.",
                        )
                    ],
                }
            )
        return state.model_copy(
            update={
                "plan": best_v0,
                "history": [snap0, snap1],
                "review": snap0.review,
                "status": "NEEDS_REVIEW",
                "metadata": RunMetadata(run_id=uuid4().hex, model="openai/gpt-oss-120b", latency_ms=250),
            }
        )

    monkeypatch.setattr(api_mod, "run_graph", fake_run_graph)

    with TestClient(app) as client:
        app.state.llm_client = MockLLMClient()
        res_ok = client.post("/api/plans", json={**PROFILE_B, "lesson_id": "B16"})
        assert res_ok.status_code == 201
        plan_body = res_ok.json()
        assert plan_body["version"] == 3
        assert plan_body["review_status"] == "NEEDS_REVIEW"
        assert plan_body["warnings"]

        snaps = client.get("/api/sessions/snapshots").json()
        assert [s["version"] for s in snaps] == [3, 2, 1]
        assert "rollback tự động" in snaps[0]["diff_summary"][0]

        mode["fail"] = True
        res_fail = client.post("/api/plans", json={**PROFILE_B, "lesson_id": "B16"})
        assert res_fail.status_code == 502
        assert "WORKFLOW_LLM" in res_fail.json()["detail"]


def test_chat_edit_ai_local_patch_revalidates_and_replan_calls_run_graph(monkeypatch):
    profile = ClassroomProfile(**PROFILE_B)
    base_v0 = api_mod._build_grounded_plan(profile, lesson_id="B24").model_copy(update={"id": "b24_init", "version": 1})
    practice_act = next(a for a in base_v0.activities if a.id == "practice")
    updated_desc = practice_act.description + " (Đã bổ sung ví dụ phân biệt P_n, A_n^k, C_n^k.)"

    patch_resp = PlanPatch(
        patches=[ActivityPatch(activity_id="practice", description=updated_desc)],
    )
    critic_resp = _make_sample_review(passed=True, blocking=0, score=91.0).model_copy(
        update={"answer_checks": confirmed_answers(base_v0)}
    )
    math_pass = MathVerificationResult(status="PASS", problem_type="combinatorics")
    mock_llm = MockLLMClient(queued_responses=[patch_resp, matching_solutions(base_v0), critic_resp])

    monkeypatch.setattr(api_mod.validators, "run_validators_with_math", lambda plan, spec, ctx: ([], [math_pass]))

    replanned_b25 = api_mod._build_grounded_plan(profile, lesson_id="B25").model_copy(
        update={"id": "b25_replanned", "version": 0, "review_status": "VERIFIED"}
    )
    replan_run_id = uuid4().hex
    replan_calls: list[GraphState] = []

    def fake_run_graph(state: GraphState) -> GraphState:
        replan_calls.append(state)
        return state.model_copy(
            update={
                "plan": replanned_b25,
                "history": [VersionSnapshot(version=0, plan=replanned_b25, review=_make_sample_review())],
                "review": _make_sample_review(),
                "status": "VERIFIED",
                "metadata": RunMetadata(run_id=replan_run_id, model="openai/gpt-oss-120b", latency_ms=310),
            }
        )

    monkeypatch.setattr(api_mod, "run_graph", fake_run_graph)

    with TestClient(app) as client:
        # Save initial plan offline, then enable AI client for chat-edit & replan
        created = client.post("/api/plans", json={**PROFILE_B, "lesson_id": "B24"})
        assert created.status_code == 201
        v1 = created.json()

        app.state.llm_client = mock_llm
        edit_res = client.post(
            f"/api/plans/{v1['id']}/chat-edit",
            json={
                "text": "Thêm ví dụ phân biệt chỉnh hợp và tổ hợp ở hoạt động luyện tập",
                "activity_id": "practice",
            },
        )
        assert edit_res.status_code == 200
        edit_body = edit_res.json()
        assert edit_body["action"] == "edit_activity"
        assert edit_body["plan"]["version"] == 2
        assert edit_body["plan"]["review_status"] == "VERIFIED"
        assert edit_body["plan"]["activities"][0] == v1["activities"][0]
        assert "phân biệt P_n, A_n^k, C_n^k" in edit_body["plan"]["activities"][2]["description"]
        assert edit_body["snapshot"]["review"]["quality_score"] == 91.0

        replan_res = client.post(
            f"/api/plans/{edit_body['plan']['id']}/chat-edit",
            json={
                "text": "Đổi sang Bài 25 Nhị thức Newton",
                "lesson_id": "B25",
                "confirm_replan": True,
            },
        )
        assert replan_res.status_code == 200
        replan_body = replan_res.json()
        assert replan_body["action"] == "replan"
        assert replan_body["plan"]["version"] == 3
        assert replan_body["plan"]["lesson_id"] == "B25"
        assert len(replan_calls) == 1
        assert replan_calls[0].request.lesson_id == "B25"

        logs = client.get("/api/sessions/run-logs").json()
        assert len(logs) == 2
        assert logs[0]["run_id"] == replan_run_id


def test_qa_endpoint_multi_turn_history_calls_answer_qa_with_history(monkeypatch):
    single_calls: list[tuple[str, str | None]] = []
    history_calls: list[tuple[str, str | None, list[dict[str, str]]]] = []

    sample_answer = ChatAnswer(
        answer="Chỉnh hợp quan tâm thứ tự, tổ hợp không quan tâm thứ tự.",
        abstained=False,
        citations=[
            ChatCitation(
                chunk_id="T2_B24_DEF01",
                lesson_id="B24",
                printed_page=67,
                quote="Chỉnh hợp chập k của n phần tử...",
            )
        ],
        scoped_lesson_id="B24",
    )

    def _fake_answer_qa(question: str, *, lesson_id: str | None = None, context=None):
        single_calls.append((question, lesson_id))
        return sample_answer

    def _fake_answer_qa_with_history(
        question: str,
        *,
        history=None,
        lesson_id: str | None = None,
        context=None,
        max_history_turns: int = 6,
    ):
        history_calls.append((question, lesson_id, list(history or [])))
        return sample_answer

    monkeypatch.setattr(api_mod, "answer_qa", _fake_answer_qa)
    monkeypatch.setattr(api_mod, "answer_qa_with_history", _fake_answer_qa_with_history)

    history = [
        {"role": "user", "content": "Phân biệt chỉnh hợp và tổ hợp?"},
        {"role": "assistant", "content": "Chỉnh hợp có xét thứ tự, tổ hợp thì không."},
    ]

    with TestClient(app) as client:
        app.state.llm_client = MockLLMClient()

        res1 = client.post(
            "/api/qa",
            json={"text": "Phân biệt chỉnh hợp và tổ hợp?", "lesson_id": "B24"},
        )
        assert res1.status_code == 200
        body1 = res1.json()
        assert body1["abstained"] is False
        assert body1["history_turns_used"] == 0
        assert len(single_calls) == 1
        assert len(history_calls) == 0

        res2 = client.post(
            "/api/qa",
            json={
                "text": "Cho ví dụ cụ thể về hai khái niệm đó?",
                "lesson_id": "B24",
                "history": history,
            },
        )
        assert res2.status_code == 200
        body2 = res2.json()
        assert body2["abstained"] is False
        assert body2["history_turns_used"] == 2
        assert len(single_calls) == 1
        assert len(history_calls) == 1
        assert history_calls[0][0] == "Cho ví dụ cụ thể về hai khái niệm đó?"
        assert history_calls[0][1] == "B24"
        assert history_calls[0][2] == history


def test_qa_endpoint_offline_follow_up_uses_history_and_rejects_invalid_lesson_id():
    history = [
        {"role": "user", "content": "Phân biệt chỉnh hợp và tổ hợp"},
        {"role": "assistant", "content": "Chỉnh hợp xét thứ tự, tổ hợp không xét thứ tự."},
    ]

    with TestClient(app) as client:
        app.state.llm_client = None

        follow_up = client.post(
            "/api/qa",
            json={
                "text": "Cho ví dụ cụ thể về hai khái niệm đó?",
                "lesson_id": "B24",
                "history": history,
            },
        )
        assert follow_up.status_code == 200
        body = follow_up.json()
        assert body["abstained"] is False
        assert body["history_turns_used"] == 2
        assert len(body["citations"]) >= 1
        assert any(c["lesson_id"] == "B24" for c in body["citations"])

        for bad_lesson in ("B05", "B99"):
            invalid_res = client.post(
                "/api/qa",
                json={"text": "Khái niệm cơ bản là gì?", "lesson_id": bad_lesson},
            )
            assert invalid_res.status_code == 200
            invalid_body = invalid_res.json()
            assert invalid_body["abstained"] is True
            assert invalid_body["citations"] == []
            assert invalid_body["source"] is None


def test_week4_export_endpoints_cover_all_6_chapters_and_90min_profiles():
    cases = [
        ("B02", 45, "Toan10_T1_B02_"),
        ("B03", 90, "Toan10_T1_B03_"),
        ("B13", 45, "Toan10_T1_B13_"),
        ("B16", 90, "Toan10_T2_B16_"),
        ("B24", 45, "Toan10_T2_B24_"),
        ("B26", 45, "Toan10_T2_B26_"),
    ]
    with TestClient(app) as client:
        app.state.llm_client = None
        for lesson_id, duration_min, expected_prefix in cases:
            created = client.post(
                "/api/plans",
                json={**PROFILE_B, "duration_min": duration_min, "lesson_id": lesson_id},
            )
            assert created.status_code == 201, f"Failed {lesson_id}: {created.text}"
            plan_id = created.json()["id"]

            for fmt, expected_mime, magic in (
                (
                    "docx",
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    b"PK\x03\x04",
                ),
                ("pdf", "application/pdf", b"%PDF-"),
            ):
                for include_answers in ("true", "false"):
                    res = client.get(
                        f"/api/plans/{plan_id}/export?fmt={fmt}&include_answers={include_answers}"
                    )
                    assert res.status_code == 200
                    assert res.headers["content-type"].startswith(expected_mime)
                    assert expected_prefix in res.headers.get("content-disposition", "")
                    assert res.content.startswith(magic)

                    if fmt == "pdf" and include_answers == "false":
                        pdf_doc = pymupdf.open(stream=res.content, filetype="pdf")
                        try:
                            assert sum(len(page.get_images()) for page in pdf_doc) == 0
                        finally:
                            pdf_doc.close()


@pytest.mark.parametrize(
    ("text", "minutes_may_change"),
    [
        ("Thêm một gợi ý ngắn cho nhóm Hỗ trợ ở hoạt động luyện tập", False),
        ("Kéo dài hoạt động luyện tập thêm 2 phút và thêm gợi ý", True),
    ],
)
def test_ai_edit_changes_minutes_only_when_the_teacher_asks(monkeypatch, text, minutes_may_change):
    # Seen in a live run: "add a short hint" also added 2 minutes, so the lesson no longer fitted 45 minutes.
    monkeypatch.setattr(api_mod.validators, "run_validators_with_math", lambda *_args: ([], []))
    with TestClient(app) as client:
        v1 = client.post("/api/plans", json={**PROFILE_B, "lesson_id": "B24"}).json()
        before = next(a for a in v1["activities"] if a["id"] == "practice")
        patch = PlanPatch(patches=[
            ActivityPatch(
                activity_id="practice", description="Mô tả mới có gợi ý.", minutes=before["minutes"] + 2,
            )
        ])
        app.state.llm_client = MockLLMClient(queued_responses=[patch, _make_sample_review()])
        res = client.post(f"/api/plans/{v1['id']}/chat-edit", json={"text": text, "activity_id": "practice"})
        assert res.status_code == 200
        after = next(a for a in res.json()["plan"]["activities"] if a["id"] == "practice")
        assert after["description"] == "Mô tả mới có gợi ý."
        assert after["minutes"] == before["minutes"] + (2 if minutes_may_change else 0)


def test_export_inline_query_toggles_content_disposition():
    with TestClient(app) as client:
        plan = client.post("/api/plans", json={**PROFILE_B, "lesson_id": "B16"}).json()
        plan_id = plan["id"]

        for include_answers in ("true", "false"):
            inline_res = client.get(
                f"/api/plans/{plan_id}/export?fmt=pdf&include_answers={include_answers}&inline=true"
            )
            assert inline_res.status_code == 200
            assert inline_res.headers["content-type"].startswith("application/pdf")
            assert inline_res.headers["content-disposition"].startswith("inline; filename=")
            assert inline_res.content.startswith(b"%PDF-")

            download_res = client.get(
                f"/api/plans/{plan_id}/export?fmt=pdf&include_answers={include_answers}"
            )
            assert download_res.status_code == 200
            assert download_res.headers["content-disposition"].startswith("attachment; filename=")
            assert download_res.content.startswith(b"%PDF-")


def test_patch_plan_manual_edit_persists_new_version_and_blocks_pii():
    with TestClient(app) as client:
        created = client.post("/api/plans", json={**PROFILE_B, "lesson_id": "B16"}).json()
        plan_id = created["id"]

        new_exit = [
            {
                "id": "ET1",
                "bloom_level": "remember",
                "question": "Trục đối xứng của $y = x^2 - 4x + 3$ là gì?",
                "options": ["A. x = 2", "B. x = -2", "C. x = 1", "D. x = 4"],
                "answer": "A. Vì -b/(2a) = 2.",
            }
        ]
        res = client.patch(
            f"/api/plans/{plan_id}",
            json={
                "title": "Hàm số bậc hai (Bản giáo viên chỉnh tay)",
                "objectives": ["Xác định đúng đỉnh và trục đối xứng của parabol."],
                "answer": "Đỉnh I(2; -1), trục đối xứng x = 2.",
                "pivot_rules": ["Nếu lớp nhanh: cho thêm bài tìm GTLN/GTNN trên đoạn."],
                "exit_ticket": new_exit,
            },
        )
        assert res.status_code == 200, res.text
        updated = res.json()
        assert updated["id"] != plan_id
        assert updated["parent_id"] == plan_id
        assert updated["version"] == created["version"] + 1
        assert updated["review_status"] == "DRAFT"
        assert updated["title"] == "Hàm số bậc hai (Bản giáo viên chỉnh tay)"
        assert updated["answer"] == "Đỉnh I(2; -1), trục đối xứng x = 2."
        assert updated["exit_ticket"][0]["question"] == new_exit[0]["question"]

        versions = client.get(f"/api/plans/{updated['id']}/versions")
        assert versions.status_code == 200
        assert len(versions.json()) >= 2

        docx_res = client.get(f"/api/plans/{updated['id']}/export?fmt=docx&include_answers=true")
        assert docx_res.status_code == 200
        docx_text = "\n".join(p.text for p in Document(io.BytesIO(docx_res.content)).paragraphs)
        assert "Bản giáo viên chỉnh tay" in docx_text or "BẢN GIÁO VIÊN CHỈNH TAY" in docx_text
        assert "Đỉnh I(2; -1), trục đối xứng x = 2." in docx_text

        pii_res = client.patch(
            f"/api/plans/{updated['id']}",
            json={"answer": "Liên hệ em Nguyễn Văn An qua số 0912345678."},
        )
        assert pii_res.status_code == 422

def test_a_failed_ai_edit_leaves_the_plan_unchanged():
    # A note pasted into the description used to look like a finished edit.
    with TestClient(app) as client:
        v1 = client.post("/api/plans", json={**PROFILE_B, "lesson_id": "B24"}).json()
        app.state.llm_client = MockLLMClient(queued_responses=[LLMError("rate_limit_wait_too_long")])
        body = client.post(
            f"/api/plans/{v1['id']}/chat-edit", json={"text": "Thêm một ví dụ", "activity_id": "practice"}
        ).json()
        assert body["action"] == "clarify"
        assert body["plan"] is None
        assert "giữ nguyên" in body["message"]
        assert [plan["id"] for plan in client.get("/api/plans").json()] == [v1["id"]]


def test_whole_plan_edit_asks_before_rewriting():
    with TestClient(app) as client:
        v1 = client.post("/api/plans", json={**PROFILE_B, "lesson_id": "B24"}).json()
        body = client.post(
            f"/api/plans/{v1['id']}/chat-edit", json={"text": "Thêm nhiều hoạt động nhóm", "whole_plan": True}
        ).json()
        assert body["action"] == "replan"
        assert body["requires_confirmation"] is True
        assert body["plan"] is None

def _plan_with_worksheets() -> LessonPlan:
    return LessonPlan.model_validate_json((FIXTURES_DIR / "mock_lesson_plan.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "phần hoạt động 3 sản phẩm phải ghi chi tiết hơn",
            ["tiers[0].expected_product", "tiers[1].expected_product", "tiers[2].expected_product", "expected_product"],
        ),
        ("Mức B: viết sản phẩm chi tiết hơn", ["tiers[1].expected_product"]),
        ("Mức A: thêm một gợi ý", ["tiers[0]"]),
        ("Hướng dẫn giáo viên từng bước rõ hơn", ["teacher_action"]),
        ("Hướng dẫn giáo viên rõ hơn và rút ngắn 2 phút", ["teacher_action", "minutes"]),
        (
            "Thêm bài toán tính số sản phẩm bán được",
            ["description", "teacher_action", "student_action", "expected_product", "tiers"],
        ),
    ],
)
def test_an_ai_edit_may_only_change_the_part_the_teacher_names(text, expected):
    practice = next(a for a in _plan_with_worksheets().activities if a.tiers)
    assert api_mod._editable_activity_fields(text, practice) == expected


def test_an_ai_edit_keeps_the_answer_checks_of_untouched_questions():
    # Seen in a live run: asking for a clearer product also dropped every automatic answer check.
    plan = _plan_with_worksheets()
    before = next(a for a in plan.activities if a.tiers)
    assert any(tier.verification for tier in before.tiers)
    reply = {"patches": [{
        "activity_id": before.id,
        "description": "Mô tả mới.",
        "tiers": [{"tier": tier.tier, "verification": None} for tier in before.tiers],
    }]}
    client = MockLLMClient(queued_responses=[reply, matching_solutions(plan), _make_sample_review()])
    edited, _ = api_mod._apply_ai_local_edit(uuid4().hex, plan, before, "Viết hay hơn", client=client)
    after = next(a for a in edited.activities if a.id == before.id)
    assert after.description == "Mô tả mới."
    assert after.tiers == before.tiers

def test_an_ai_edit_does_not_add_worksheets_to_an_activity_without_them():
    theory = next(a for a in _plan_with_worksheets().activities if not a.tiers)
    assert "tiers" not in api_mod._editable_activity_fields("Thêm một ví dụ thực tế", theory)


@pytest.mark.parametrize(
    ("text", "expected_codes"),
    [
        ("Mức A: giải lại và sửa đáp án cho đúng", {"TEACHER_EDIT", "ANSWER_INCORRECT"}),
        ("Mức B: giải lại và sửa đáp án cho đúng", {"TEACHER_EDIT"}),
        ("Mức A: sửa theo ghi chú kiểm tra", {"TEACHER_EDIT", "ANSWER_INCORRECT"}),
        ("Mức A: thêm một gợi ý", {"TEACHER_EDIT"}),
    ],
)
def test_ai_correction_is_told_what_the_check_found_in_that_part(monkeypatch, text, expected_codes):
    # Seen in a live run: asked only to correct the answer, the model replaced a right part and kept the wrong one.
    plan = _plan_with_worksheets()
    index, activity = next((i, a) for i, a in enumerate(plan.activities) if a.tiers)
    finding = Issue(
        severity="critical", source="critic", code="ANSWER_INCORRECT", activity_id=activity.id,
        field_path=f"activities[{index}].tiers[0].answer", evidence="Giải lại được: x = 2.", suggestion="Sửa đáp án.",
    )
    review = _make_sample_review().model_copy(update={"issues": [finding]})
    seen: dict[str, set[str]] = {}

    def capture(_plan, sent_review, _hard_issues, *, llm):
        seen["codes"] = {issue.code for issue in sent_review.issues}
        raise ValueError("stop here")

    monkeypatch.setattr(api_mod.designer, "patch_lesson_plan", capture)
    with TestClient(app) as client:
        client.post("/api/plans", json={**PROFILE_B, "lesson_id": "B16"})
        sid = client.cookies.get("soan_toan_session")
        saved = api_mod.history.save_version(sid, VersionSnapshot(version=1, plan=plan, review=review))
        app.state.llm_client = MockLLMClient(queued_responses=[])
        res = client.post(
            f"/api/plans/{saved.plan.id}/chat-edit", json={"text": text, "activity_id": activity.id},
        )
        assert res.status_code == 200, res.text
        assert seen["codes"] == expected_codes


def _saved_plan_with_finding(client, index: int, **finding) -> tuple[LessonPlan, str]:
    plan = _plan_with_worksheets()
    activity = plan.activities[index]
    issue = Issue(severity="major", source="critic", activity_id=activity.id, suggestion="Sửa lại.", **finding)
    review = _make_sample_review().model_copy(update={"issues": [issue]})
    client.post("/api/plans", json={**PROFILE_B, "lesson_id": "B16"})
    sid = client.cookies.get("soan_toan_session")
    saved = api_mod.history.save_version(sid, VersionSnapshot(version=1, plan=plan, review=review))
    return saved.plan, sid


def test_a_note_about_an_activity_reaches_the_ai_even_when_its_field_is_not_editable(monkeypatch):
    seen = []

    def capture(_plan, review, _hard_issues, *, llm):
        seen.extend((issue.code, issue.field_path) for issue in review.issues)
        raise ValueError("stop here")

    monkeypatch.setattr(api_mod.designer, "patch_lesson_plan", capture)
    with TestClient(app) as client:
        plan, _ = _saved_plan_with_finding(
            client, 1, code="GROUP_SIZE", field_path="activities[1]", evidence="Các nhóm cộng lại là 41, lớp có 40.",
        )
        app.state.llm_client = MockLLMClient(queued_responses=[])
        client.post(
            f"/api/plans/{plan.id}/chat-edit",
            json={"text": "Sửa theo ghi chú kiểm tra", "activity_id": plan.activities[1].id},
        )
    assert ("GROUP_SIZE", "description") in seen


@pytest.mark.parametrize("refuses_twice", [False, True])
def test_a_refused_small_edit_is_asked_again_and_never_becomes_a_new_plan(monkeypatch, refuses_twice):
    # Seen live: a remark on one question ended in an offer to write the whole lesson plan again.
    monkeypatch.setattr(api_mod.validators, "run_validators_with_math", lambda *_args: ([], []))
    with TestClient(app) as client:
        plan, sid = _saved_plan_with_finding(
            client, 1, code="CLARITY", field_path="activities[1].description", evidence="Mô tả chưa rõ.",
        )
        target = plan.activities[1]
        refusal = PlanPatch(requires_replan=True, reason="Không sửa cục bộ được.")
        patch = PlanPatch(patches=[ActivityPatch(activity_id=target.id, description="Mô tả rõ hơn.")])
        replies = iter([refusal, refusal if refuses_twice else patch])
        monkeypatch.setattr(api_mod.designer, "patch_lesson_plan", lambda *_args, **_kwargs: next(replies))
        app.state.llm_client = MockLLMClient(queued_responses=[matching_solutions(plan), _make_sample_review()])
        versions_before = len(api_mod.history.list(sid))
        body = client.post(
            f"/api/plans/{plan.id}/chat-edit",
            json={"text": "Sửa theo ghi chú kiểm tra", "activity_id": target.id},
        ).json()
        assert body["requires_confirmation"] is False
        if refuses_twice:
            assert body["action"] == "clarify" and body["plan"] is None
            assert len(api_mod.history.list(sid)) == versions_before
        else:
            assert body["action"] == "edit_activity"
            assert body["plan"]["activities"][1]["description"] == "Mô tả rõ hơn."


def _plan_with_wrong_exit_answers(client) -> tuple[LessonPlan, str]:
    """Seen live: two end-of-lesson questions with a wrong letter, and no way to have the AI fix them."""
    plan = _plan_with_worksheets()
    plan = plan.model_copy(update={"exit_ticket": [
        BloomAssessmentItem(
            id=f"ET{number}", bloom_level="understand", question=f"Câu hỏi số {number}?",
            options=["A. 1", "B. 2", "C. 3", "D. 4"], answer="C. Đáp án ghi sai.",
        )
        for number in (1, 2, 3)
    ]})
    issues = [
        Issue(
            severity="critical", source="critic", code="ANSWER_INCORRECT", field_path=f"exit_ticket[{index}].answer",
            evidence="Giải lại được phương án khác.",
            suggestion="Tự giải lại câu này. Giáo án đã qua một lượt sửa mà câu này vẫn sai, nên hãy thay hẳn câu khác.",
        )
        for index in range(2)
    ]
    review = _make_sample_review().model_copy(update={"issues": issues})
    client.post("/api/plans", json={**PROFILE_B, "lesson_id": "B16"})
    sid = client.cookies.get("soan_toan_session")
    saved = api_mod.history.save_version(sid, VersionSnapshot(version=1, plan=plan, review=review))
    return saved.plan, sid


def _flagged(*places: str, **extra) -> dict:
    return {"places": [{"place": place, "note": "AI giải lại ra: phương án B.", **extra} for place in places]}


@pytest.fixture
def no_validators(monkeypatch):
    monkeypatch.setattr(api_mod.validators, "run_validators_with_math", lambda *_args: ([], []))


def test_every_flagged_place_is_fixed_in_one_version(no_validators):
    with TestClient(app) as client:
        plan, sid = _plan_with_wrong_exit_answers(client)
        first, second = plan.exit_ticket[:2]
        reply = PlanPatchReply(exit_ticket=[
            ExitTicketPatchReply(id=first.id, answer="B. Vì giải ra như vậy."),
            ExitTicketPatchReply(id=second.id, answer="D. Vì giải ra như vậy."),
        ])
        app.state.llm_client = llm = MockLLMClient(
            queued_responses=[reply, matching_solutions(plan), _make_sample_review()],
        )
        try:
            versions_before = len(api_mod.history.list(sid))
            body = client.post(
                f"/api/plans/{plan.id}/fix-flagged", json=_flagged(f"exit-{first.id}", f"exit-{second.id}"),
            ).json()
        finally:
            app.state.llm_client = None
        assert [item["answer"][0] for item in body["plan"]["exit_ticket"][:2]] == ["B", "D"]
        assert body["plan"]["activities"] == plan.model_dump(mode="json")["activities"]
        assert body["snapshot"]["plan"]["id"] == body["plan"]["id"] and body["snapshot"]["review"]
        assert len(api_mod.history.list(sid)) == versions_before + 1
        prompt = llm.calls[0].user_prompt
        assert "AI giải lại ra: phương án B." in prompt
        # A first correction keeps the question, so the advice to replace it must not reach the model.
        assert "thay hẳn" not in prompt
        client.post(f"/api/plans/{plan.id}/rollback")
        assert api_mod.history.list(sid)[0].exit_ticket[0].answer == first.answer


def test_a_finished_fix_is_kept_when_the_quota_ends_before_the_check(monkeypatch, no_validators):
    """Seen live: the correction was done, the daily quota ended at the check, and the correction was thrown away."""
    with TestClient(app) as client:
        plan, _ = _plan_with_wrong_exit_answers(client)
        first = plan.exit_ticket[0]
        reply = PlanPatchReply(exit_ticket=[ExitTicketPatchReply(id=first.id, answer="B. Giải ra như vậy.")])
        quota = LLMError("rate_limit_wait_too_long", status_code=429)

        def no_quota(*_args, **_kwargs):
            raise quota

        monkeypatch.setattr(api_mod.critic, "solve_questions", no_quota)
        app.state.llm_client = MockLLMClient(queued_responses=[reply])
        fixed = client.post(f"/api/plans/{plan.id}/fix-flagged", json=_flagged(f"exit-{first.id}")).json()
        app.state.llm_client = MockLLMClient(queued_responses=[quota])
        refused = client.post(f"/api/plans/{plan.id}/fix-flagged", json=_flagged(f"exit-{first.id}")).json()
        app.state.llm_client = None
    assert fixed["plan"]["exit_ticket"][0]["answer"] == "B. Giải ra như vậy."
    assert fixed["snapshot"]["review"] is None and fixed["plan"]["review_status"] == "NEEDS_REVIEW"
    assert refused["plan"] is None and "hết lượt gọi" in refused["message"]


def test_fixing_one_exit_question_solves_only_that_question_again(no_validators):
    with TestClient(app) as client:
        plan, sid = _plan_with_wrong_exit_answers(client)
        first, second = plan.exit_ticket[:2]
        reviewed = api_mod.history.list_snapshots(sid, plan_id=plan.id, ascending=False)[0]
        remark = Issue(
            severity="major", source="critic", code="CLARITY", activity_id=plan.activities[1].id,
            field_path="activities[1].description", evidence="Mô tả chưa rõ.", suggestion="Viết rõ hơn.",
        )
        verdicts = [
            verdict.model_copy(update={"correct": verdict.id not in {first.id, second.id}})
            for verdict in confirmed_answers(plan)
        ]
        review = reviewed.review.model_copy(
            update={"issues": [*reviewed.review.issues, remark], "answer_checks": verdicts},
        )
        plan = api_mod.history.save_version(
            sid, VersionSnapshot(version=2, plan=plan.model_copy(update={"id": uuid4().hex, "version": 2}), review=review),
        ).plan
        reply = PlanPatchReply(exit_ticket=[ExitTicketPatchReply(id=first.id, answer="B. Giải ra như vậy.")])
        solved = IndependentSolutions.model_validate({"solutions": [{"id": first.id, "result": "2", "choice": "B"}]})
        app.state.llm_client = llm = MockLLMClient(queued_responses=[reply, solved])
        body = client.post(f"/api/plans/{plan.id}/fix-flagged", json=_flagged(f"exit-{first.id}")).json()
        app.state.llm_client = None
    assert [call.operation for call in llm.calls] == ["lesson_patch", "answer_check"]
    assert second.question not in llm.calls[1].user_prompt
    now = body["snapshot"]["review"]
    assert {check["id"]: check["correct"] for check in now["answer_checks"]} == {
        verdict.id: verdict.id != second.id for verdict in verdicts
    }
    # The other question is still wrong and the remark on activity 2 still stands.
    assert [issue["field_path"] for issue in now["issues"]] == ["exit_ticket[1].answer", "activities[1].description"]
    assert now["blocking_count"] == 1


def test_a_place_still_wrong_after_a_correction_gets_a_new_question(monkeypatch):
    seen = []

    def capture(_plan, review, _hard_issues, *, llm):
        seen.extend(review.issues)
        raise ValueError("stop here")

    monkeypatch.setattr(api_mod.designer, "patch_lesson_plan", capture)
    with TestClient(app) as client:
        plan, sid = _plan_with_wrong_exit_answers(client)
        app.state.llm_client = MockLLMClient(queued_responses=[])
        versions_before = len(api_mod.history.list(sid))
        body = client.post(
            f"/api/plans/{plan.id}/fix-flagged", json=_flagged(f"exit-{plan.exit_ticket[0].id}", second_try=True),
        ).json()
        app.state.llm_client = None
        assert body["plan"] is None and "giữ nguyên" in body["message"]
        assert len(api_mod.history.list(sid)) == versions_before
    assert {issue.code for issue in seen} == {"TEACHER_EDIT", "ANSWER_INCORRECT"}
    assert all("thay" in issue.suggestion for issue in seen)
    # The other question is wrong too, but nobody asked about it here.
    assert all("[1]" not in issue.field_path for issue in seen)


def test_a_worksheet_and_an_exit_question_are_fixed_by_one_request(no_validators):
    with TestClient(app) as client:
        plan, _ = _plan_with_wrong_exit_answers(client)
        practice = next(activity for activity in plan.activities if activity.tiers)
        first = plan.exit_ticket[0]
        reply = PlanPatchReply.model_validate({
            "patches": [{"activity_id": practice.id, "tiers": [
                {"tier": "support", "answer": "Đáp án đã giải lại."},
                {"tier": "extension", "answer": "Phần không ai nhờ sửa."},
            ]}],
            "exit_ticket": [{"id": first.id, "answer": "B. Giải ra như vậy."}],
        })
        app.state.llm_client = llm = MockLLMClient(
            queued_responses=[reply, matching_solutions(plan), _make_sample_review()],
        )
        body = client.post(
            f"/api/plans/{plan.id}/fix-flagged", json=_flagged("tier-support", f"exit-{first.id}"),
        ).json()
        app.state.llm_client = None
    tiers = next(item for item in body["plan"]["activities"] if item["id"] == practice.id)["tiers"]
    assert tiers[0]["answer"] == "Đáp án đã giải lại."
    assert [tier["answer"] for tier in tiers[1:]] == [tier.answer for tier in practice.tiers[1:]]
    assert body["plan"]["exit_ticket"][0]["answer"] == "B. Giải ra như vậy."
    # A rewritten worksheet is read by the reviewer again.
    assert [call.operation for call in llm.calls].count("lesson_review") == 1


def test_one_place_that_cannot_be_fixed_does_not_stop_the_others(monkeypatch, no_validators):
    with TestClient(app) as client:
        plan, _ = _plan_with_wrong_exit_answers(client)
        target = plan.activities[1]

        def patch(_plan, review, _hard_issues, *, llm):
            if any((issue.field_path or "").startswith("exit_ticket") for issue in review.issues):
                raise ValueError("refused")
            return PlanPatch(patches=[ActivityPatch(activity_id=target.id, description="Mô tả rõ hơn.")])

        monkeypatch.setattr(api_mod.designer, "patch_lesson_plan", patch)
        app.state.llm_client = MockLLMClient(queued_responses=[matching_solutions(plan), _make_sample_review()])
        body = client.post(
            f"/api/plans/{plan.id}/fix-flagged",
            json=_flagged(f"exit-{plan.exit_ticket[0].id}", f"activity-{target.id}"),
        ).json()
        app.state.llm_client = None
        assert body["plan"]["activities"][1]["description"] == "Mô tả rõ hơn."
        assert body["plan"]["exit_ticket"] == plan.model_dump(mode="json")["exit_ticket"]


def test_a_place_nobody_checked_is_checked_and_not_rewritten(no_validators):
    with TestClient(app) as client:
        plan, _ = _plan_with_wrong_exit_answers(client)
        app.state.llm_client = llm = MockLLMClient(
            queued_responses=[matching_solutions(plan), _make_sample_review()],
        )
        body = client.post(
            f"/api/plans/{plan.id}/fix-flagged", json=_flagged(f"exit-{plan.exit_ticket[0].id}", recheck_only=True),
        ).json()
        app.state.llm_client = None
        assert body["snapshot"]["review"] and body["plan"]["id"] != plan.id
        assert body["plan"]["exit_ticket"] == plan.model_dump(mode="json")["exit_ticket"]
        assert all(call.operation != "lesson_patch" for call in llm.calls)


def test_a_request_about_exit_question_two_changes_only_that_question(no_validators):
    with TestClient(app) as client:
        plan, _ = _plan_with_wrong_exit_answers(client)
        first, second = plan.exit_ticket[:2]
        reply = PlanPatchReply(exit_ticket=[
            ExitTicketPatchReply(id=first.id, question="Câu không ai nhờ đổi?"),
            ExitTicketPatchReply(id=second.id, question="Câu mới dễ hơn?"),
        ])
        app.state.llm_client = MockLLMClient(
            queued_responses=[reply, matching_solutions(plan), _make_sample_review()],
        )
        body = client.post(
            f"/api/plans/{plan.id}/chat-edit", json={"text": "Câu 2: đổi sang câu dễ hơn", "exit_ticket": True},
        ).json()
        app.state.llm_client = None
        questions = [item["question"] for item in body["plan"]["exit_ticket"]]
        assert questions[:2] == [first.question, "Câu mới dễ hơn?"]


def test_without_ai_a_correction_is_refused_instead_of_noted_in_the_plan():
    with TestClient(app) as client:
        app.state.llm_client = None
        plan, sid = _saved_plan_with_finding(
            client, 1, code="CLARITY", field_path="activities[1].description", evidence="Mô tả chưa rõ.",
        )
        versions_before = len(api_mod.history.list(sid))
        body = client.post(
            f"/api/plans/{plan.id}/chat-edit",
            json={"text": "Sửa theo ghi chú kiểm tra", "activity_id": plan.activities[1].id},
        ).json()
        assert body["action"] == "clarify" and body["plan"] is None
        assert len(api_mod.history.list(sid)) == versions_before


def _qa_reply(answer: str, note: str = "", chunk_id: str | None = "T1_B12_DEF01", abstained: bool = False):
    from backend.qa import _QAReply

    citations = [] if chunk_id is None else [ChatCitation(chunk_id=chunk_id, lesson_id="B12", printed_page=1)]
    return _QAReply(answer=answer, teacher_note=note, abstained=abstained, citations=citations)


def _ask_with_replies(payload: dict, *replies):
    with TestClient(app) as client:
        app.state.llm_client = llm = MockLLMClient(queued_responses=list(replies))
        try:
            return client.post("/api/qa", json=payload).json(), llm
        finally:
            app.state.llm_client = None


def test_a_teaching_question_is_answered_and_the_ai_part_is_kept_apart():
    """The page's own suggestion "Lỗi sai thường gặp" used to be refused: the textbook never lists mistakes."""
    from backend.qa import TEACHER_NOTE_HEADING

    body, llm = _ask_with_replies(
        {"text": "Học sinh thường mắc những lỗi sai nào khi học bài Số gần đúng và sai số?", "lesson_id": "B12"},
        _qa_reply("Sai số tuyệt đối là $|a-b|$ (Xem DEF01).", "Hay nhầm $\nd$ với sai số tương đối (chunk) (theorem, T1_B12_DEF01).\\\nHay quên giá trị tuyệt đối (B12), xem bài B01."),
    )

    assert body["abstained"] is False and body["found_elsewhere"] is False
    textbook, note = body["answer"].split(TEACHER_NOTE_HEADING)
    assert textbook.strip() == "Sai số tuyệt đối là $|a-b|$."
    assert note.strip() == "Hay nhầm $d$ với sai số tương đối.\nHay quên giá trị tuyệt đối, xem Bài 1."
    assert body["citations"][0]["chunk_id"] == "T1_B12_DEF01"
    # The lesson must be recognisable by name: the model does not know what "B12" is.
    assert 'lesson_title="Số gần đúng và sai số"' in llm.calls[0].user_prompt


def test_advice_nobody_asked_for_is_left_out_when_the_textbook_answers_the_question():
    """The user asked for the exercises of a lesson and got five lines of teaching advice as well."""
    from backend.qa import TEACHER_NOTE_HEADING

    reply = _qa_reply("Bài tập trong SGK: viết các mệnh đề.", "Nên nhắc học sinh $x = 1$.", chunk_id="T1_B01_EXR01")
    question = {"text": "nêu các bài tập về mệnh đề", "lesson_id": "B01"}
    body, llm = _ask_with_replies(question, reply.model_copy(update={"textbook_is_enough": True}))
    assert body["answer"] == "Bài tập trong SGK: viết các mệnh đề." and len(llm.calls) == 1
    body, _ = _ask_with_replies(question, reply.model_copy(update={"teacher_note": "Ý một. • Ý hai."}))
    assert body["answer"].split(TEACHER_NOTE_HEADING)[1].strip() == "Ý một.\n• Ý hai."


def test_a_quiz_question_is_shown_only_when_a_second_solution_agrees():
    from backend.qa import TEACHER_NOTE_HEADING, _CheckedNote, _QuizItem

    quiz = [
        _QuizItem(question="Câu 1: $2+2$ bằng mấy?", options=["A. 3", "B. 4", "C. 5", "D. 6"], answer="B"),
        _QuizItem(question="Hai phương án cùng đúng?", options=["$1/2$", "$2/4$", "$3$", "$4$"], answer="A"),
        _QuizItem(question="Trùng phương án?", options=["1", "$1$", "2", "3"], answer="A"),
    ]
    reply = _qa_reply("Theo SGK.", "Lời khuyên không ai hỏi.").model_copy(update={"quiz": quiz})
    question = {"text": "Cho 3 câu trắc nghiệm", "lesson_id": "B12"}
    body, llm = _ask_with_replies(question, reply, _CheckedNote(work="", right_options=[["B"], ["A", "B"]]))
    note = body["answer"].split(TEACHER_NOTE_HEADING)[1].strip()
    assert note.startswith("Câu 1. $2+2$ bằng mấy?\nA. 3\nB. 4\nC. 5\nD. 6\nĐáp án: B")
    assert "cùng đúng" not in note and "Trùng" not in note and "Chỉ có 1 câu" in note
    assert "Đáp án" not in llm.calls[1].user_prompt.split("<quiz>")[1] and "Lời khuyên" not in note

    one = {"text": "Cho 1 câu trắc nghiệm", "lesson_id": "B12"}
    spare = reply.model_copy(update={"quiz": [quiz[0], quiz[0].model_copy(update={"question": "Câu dư?"})]})
    body, _ = _ask_with_replies(one, spare, _CheckedNote(work="", right_options=[["B"], ["D"]]))
    assert "bằng mấy" in body["answer"] and "Câu dư" not in body["answer"] and "Chỉ có" not in body["answer"]
    from backend.qa import _usable_quiz
    same_letter = [_QuizItem(question=f"Câu {n}?", options=["đúng", "sai", "khác", "không"], answer="A") for n in range(4)]
    moved = _usable_quiz(same_letter)
    assert [item.answer for item in moved] == ["B", "D", "A", "C"]
    assert all(item.options["ABCD".index(item.answer)] == "đúng" and len(set(item.options)) == 4 for item in moved)
    assert "đúng 4 phần tử" in llm.calls[0].user_prompt  # Three asked for, one spare.

    body, _ = _ask_with_replies(question, reply, _CheckedNote(work="", right_options=[["C"]]))
    assert "bằng mấy" not in body["answer"] and "chưa giải lại được" in body["answer"]


def test_a_follow_up_gets_a_quiz_only_when_the_conversation_is_about_one():
    from backend.qa import TEACHER_NOTE_HEADING, _CheckedNote, _QuizItem

    item = _QuizItem(question="$2+2$?", options=["3", "4", "5", "6"], answer="B")
    reply = _qa_reply("Một câu tương tự: có số $m$ mà $m^2 = 9$.").model_copy(update={"quiz": [item]})

    def ask(text: str, before: str):
        history = [{"role": "user", "content": before}, {"role": "assistant", "content": "Câu 1. Sai số là gì?"}]
        checked = _CheckedNote(work="", right_options=[["B"]], note="Có số $m$ mà $m^2 = 9$.")
        return _ask_with_replies({"text": text, "lesson_id": "B12", "history": history}, reply, checked)

    body, _ = ask("cho thêm 1 câu tương tự", "nêu các bài tập")
    textbook, note = body["answer"].split(TEACHER_NOTE_HEADING)
    assert "Đáp án" not in note and "m^2 = 9" in note and "m^2" not in textbook
    body, llm = ask("cho thêm 1 câu nữa", "Cho 3 câu trắc nghiệm về sai số")
    assert "Đáp án: B" in body["answer"] and "đúng 2 phần tử" in llm.calls[0].user_prompt


def test_page_splits_the_answer_at_the_heading_the_server_writes():
    from backend.qa import TEACHER_NOTE_HEADING

    page = (Path(__file__).resolve().parents[1] / "frontend/src/SupportingViews.jsx").read_text(encoding="utf-8")
    assert f'"{TEACHER_NOTE_HEADING}"' in page


def test_a_question_about_another_lesson_is_looked_up_in_the_whole_textbook():
    body, llm = _ask_with_replies(
        {"text": "Phân biệt chỉnh hợp và tổ hợp thế nào?", "lesson_id": "B12"},
        _qa_reply("Không có trong phần SGK đang tra cứu.", chunk_id=None, abstained=True),
        _qa_reply("Chỉnh hợp có thứ tự, tổ hợp thì không.", chunk_id="T2_B24_DEF01"),
    )
    assert len(llm.calls) == 2
    assert body["abstained"] is False and body["found_elsewhere"] is True
    assert body["citations"][0]["lesson_id"] == "B24"


def test_a_question_outside_the_textbook_is_still_refused():
    refusal = _qa_reply("Không có trong phần SGK đang tra cứu.", chunk_id=None, abstained=True)
    body, llm = _ask_with_replies({"text": "Thời tiết Hà Nội hôm nay thế nào?", "lesson_id": "B12"}, refusal, refusal)
    assert body["abstained"] is True and body["citations"] == [] and body["found_elsewhere"] is False
    assert len(llm.calls) == 2

    body, llm = _ask_with_replies({"text": "Công thức tính đạo hàm của sin(x) là gì?", "lesson_id": "B12"})
    assert body["abstained"] is True and llm.calls == []

    # Text without a real source is not shown, not even as a suggestion.
    unsupported = _qa_reply("Theo SGK.", "Gợi ý.", chunk_id="T1_B12_DEF99")
    body, _ = _ask_with_replies({"text": "Sai số là gì?", "lesson_id": "B12"}, unsupported, unsupported)
    assert body["abstained"] is True and "Gợi ý" not in body["answer"]


def test_exercises_the_ai_made_up_are_solved_again_before_they_are_shown():
    """Seen live: "ít nhất hai mặt ngửa" of three coins came back as 5/8 instead of 4/8."""
    from backend.qa import _CheckedNote

    question = {"text": "Cho 1 ví dụ mức Vận dụng về sai số", "lesson_id": "B12"}
    wrong = _qa_reply("Sai số tuyệt đối là $|a-b|$.", "Đáp án: $P = 5/8$")
    body, llm = _ask_with_replies(question, wrong, _CheckedNote(work="Có 4 kết quả.", note="Đáp án: $P = 4/8$"))
    assert "4/8" in body["answer"] and "5/8" not in body["answer"] and "Có 4 kết quả" not in body["answer"]
    assert [call.operation for call in llm.calls] == ["answer_qa", "answer_qa_check"]
    assert 'chunk_id="T1_B12_THM01"' in llm.calls[1].user_prompt  # The textbook's own rule to compare with.

    # When that check cannot run, the textbook part stays and the unchecked exercise is left out.
    body, _ = _ask_with_replies(question, wrong, LLMError("HTTP 429"))
    assert body["abstained"] is False and "|a-b|" in body["answer"] and "5/8" not in body["answer"]


@pytest.mark.parametrize(
    ("answer", "kept", "moved"),
    [
        ("1. $2+2$ bằng mấy?\nA. 4\nB. 5\nC. 6\nĐáp án: A", "Phần dưới đây", "bằng mấy"),
        ("Sai số tuyệt đối là $|a-b|$.\nVí dụ: đo cây được $50 \\pm 2$ cm.", "|a-b|", "đo cây"),
        ("Sai số tuyệt đối là $|a-b|$.\nVí dụ trong SGK: đo cây được $50 \\pm 2$ cm.", "đo cây", "Nhớ xem lại"),
    ],
)
def test_exercises_written_into_the_textbook_part_are_moved_to_the_ai_part(answer, kept, moved):
    from backend.qa import _check_teacher_note, _CheckedNote, _move_made_up_exercises

    raw = _move_made_up_exercises(_qa_reply(answer, "Nhớ xem lại."), "Đo cây: 50 ± 2" if "SGK" in answer else "")
    assert kept in raw.answer and moved not in raw.answer and moved in raw.teacher_note
    from_textbook = _qa_reply("Bài tập về nhà:\nBài 6.20: giải phương trình sau.")
    assert _move_made_up_exercises(from_textbook, "6.20. Giải các phương trình sau") is from_textbook
    assert "6.20" in _move_made_up_exercises(from_textbook, "không có số này").teacher_note
    invented = _qa_reply(r"Khi làm tròn $2{,}35$ thì được $2,4$.").model_copy(update={"textbook_is_enough": True})
    assert "2{,}35" in _move_made_up_exercises(invented, r"Làm tròn $18,693$ được $18,69$").teacher_note
    assert _move_made_up_exercises(invented, "Làm tròn 2.35 được 2.4") is invented
    interval = _qa_reply(r"Nghiệm là $x \in (2,3)$, dân số $3\,574\,625$, $I(-\tfrac12;\tfrac92)$.")
    assert _move_made_up_exercises(interval, "Dân số 3 574 625") is interval
    squares = _qa_reply("Phủ định đúng vì $n^2 = 0,1,4,9,…$ không có $5$.")
    assert _move_made_up_exercises(squares, "") is squares
    similar = _move_made_up_exercises(_qa_reply("Câu mới: có số tự nhiên $n$ sao cho $n^2 = 7$.", "Lời khuyên."), "có số tự nhiên n sao cho n^2")
    assert similar.teacher_note.startswith("Câu mới") and "Lời khuyên" not in similar.teacher_note and "= 7" not in similar.answer
    # Seen live: the exercise of the textbook, without a number of two digits, landed in the AI part.
    source = "Bài tập luyện tập: Dùng kí hiệu ∀ hoặc ∃ để viết các mệnh đề sau, lập mệnh đề phủ định và xét tính đúng sai"
    quoted = _qa_reply("Có trong SGK:\n- Bài tập luyện tập: dùng ký hiệu ∀ hoặc ∃ viết các mệnh đề, lập mệnh đề phủ định và xét tính đúng sai.")
    assert _move_made_up_exercises(quoted, source) is quoted
    assert "∀" in _move_made_up_exercises(quoted, "Số trung bình của mẫu số liệu là tổng chia cho cỡ mẫu").teacher_note
    example = _qa_reply("Ví dụ 1: tính $y=-2x^2+20x$ tại $x=5$.").model_copy(update={"textbook_is_enough": True})
    assert _move_made_up_exercises(example, "Ví dụ 1: Lập bảng giá trị của $y = -2x^2 + 20x$") is example
    assert "20x" in _move_made_up_exercises(example, "Ví dụ 1: Lập bảng giá trị của $y = x^2$").teacher_note
    llm = MockLLMClient(queued_responses=[_CheckedNote(work="", note="đã giải lại")])
    checked = _check_teacher_note(_qa_reply(answer, "Nhớ xem lại."), "Cho ví dụ", llm, "hash")
    assert (checked.teacher_note == "đã giải lại") is ("Đáp án" in answer)
