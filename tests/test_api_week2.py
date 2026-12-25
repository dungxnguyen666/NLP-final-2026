"""Week 2 TV4 API integration tests: syllabus, direct chunk viewer, DOCX export, chat-edit, rollback, QA."""

from __future__ import annotations

import io
import zipfile
from uuid import uuid4

import pymupdf
from docx import Document
import pytest
from fastapi.testclient import TestClient

import backend.api as api_mod
from backend.api import app
from backend.graph import build_demo_plan
from backend.schemas import (
    ActivityPatch,
    ChatAnswer,
    ChatCitation,
    ClassroomProfile,
    GraphState,
    Issue,
    MathVerificationResult,
    PlanPatch,
    ReviewResult,
    RoutingRequest,
    RunMetadata,
    TokenUsage,
    VersionSnapshot,
)
from tests.fixtures.export_text import is_hidden
from tests.fixtures.mock_llm_client import MockLLMClient, confirmed_answers, matching_solutions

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
