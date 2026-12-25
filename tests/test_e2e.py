"""End-to-end API smoke & regression tests for the Step 0 baseline."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend.api import app
from backend.schemas import SCHEMA_VERSION, LessonPlan
from tests.fixtures.export_text import is_hidden, shown

PROFILES = {
    "A": {
        "duration_min": 45,
        "class_size": 42,
        "support_pct": 60,
        "standard_pct": 30,
        "extension_pct": 10,
        "equipment": "Bảng lớp",
        "learning_gap": "Đọc tọa độ điểm trên trục Oxy",
    },
    "B": {
        "duration_min": 45,
        "class_size": 40,
        "support_pct": 30,
        "standard_pct": 50,
        "extension_pct": 20,
        "equipment": "Bảng và máy chiếu",
        "learning_gap": "",
    },
    "C": {
        "duration_min": 90,
        "class_size": 35,
        "support_pct": 10,
        "standard_pct": 30,
        "extension_pct": 60,
        "equipment": "Bảng và máy chiếu",
        "learning_gap": "",
    },
}


def test_sample_plan_endpoint_matches_v4_schema():
    with TestClient(app) as client:
        response = client.get("/api/plans/sample")
    assert response.status_code == 200
    plan = LessonPlan.model_validate(response.json())
    assert plan.id == "sample"
    assert plan.lesson_id == "B16"
    assert plan.schema_version == SCHEMA_VERSION
    assert len(plan.activities) == 4


@pytest.mark.parametrize("profile_name", ["A", "B", "C"])
def test_create_plan_with_benchmark_profiles(profile_name):
    with TestClient(app) as client:
        response = client.post("/api/plans", json=PROFILES[profile_name])
    assert response.status_code == 201
    plan = LessonPlan.model_validate(response.json())
    assert plan.version == 1
    assert plan.lesson_id == "B16"
    assert sum(activity.minutes for activity in plan.activities) + plan.buffer_min == PROFILES[profile_name]["duration_min"]


def test_create_plan_rejects_invalid_percentage_sum():
    bad_profile = {**PROFILES["B"], "extension_pct": 25}
    with TestClient(app) as client:
        response = client.post("/api/plans", json=bad_profile)
    assert response.status_code == 422


def test_patch_activity_versioning_markdown_export_and_session_isolation():
    with TestClient(app) as owner, TestClient(app) as other:
        created = owner.post("/api/plans", json=PROFILES["B"])
        assert created.status_code == 201
        plan_v1 = created.json()

        patched = owner.patch(
            f"/api/plans/{plan_v1['id']}/activities/practice",
            json={"description": "Cả lớp khảo sát y = x^2 - 4x + 3 kèm gợi ý chi tiết cho nhóm hỗ trợ."},
        )
        assert patched.status_code == 200
        plan_v2 = patched.json()
        assert plan_v2["version"] == 2
        assert plan_v2["parent_id"] == plan_v1["id"]
        assert plan_v2["activities"][2]["description"].startswith("Cả lớp khảo sát")

        # Unknown activity_id returns 404
        missing = owner.patch(
            f"/api/plans/{plan_v1['id']}/activities/nonexistent",
            json={"description": "Không tồn tại"},
        )
        assert missing.status_code == 404

        # Session isolation: another browser cannot read or patch owner's plan
        assert other.get(f"/api/plans/{plan_v1['id']}").status_code == 404
        assert (
            other.patch(
                f"/api/plans/{plan_v1['id']}/activities/practice",
                json={"description": "Không hợp lệ"},
            ).status_code
            == 404
        )

        # Markdown export matches updated version and contains Vietnamese content
        markdown = owner.get(f"/api/plans/{plan_v2['id']}/markdown?include_answers=true")
        assert markdown.status_code == 200
        assert "# Hàm số bậc hai" in markdown.text
        assert "Cả lớp khảo sát y = x^2 - 4x + 3" in markdown.text
        assert "## Đáp án dành cho giáo viên" in markdown.text

        # History lists both versions newest first
        history = owner.get("/api/plans")
        assert history.status_code == 200
        versions = [item["version"] for item in history.json()]
        assert versions == [2, 1]


def test_qa_endpoint_answers_in_scope_and_abstains_out_of_scope():
    with TestClient(app) as client:
        in_scope = client.post("/api/qa", json={"text": "Tìm tọa độ đỉnh của parabol như thế nào?"})
        assert in_scope.status_code == 200
        in_scope_body = in_scope.json()
        assert "−b/(2a)" in in_scope_body["text"]
        assert in_scope_body["source"] is not None

        out_of_scope = client.post("/api/qa", json={"text": "Công thức tính đạo hàm của sin(x) là gì?"})
        assert out_of_scope.status_code == 200
        out_body = out_of_scope.json()
        assert out_body["source"] is None
        assert out_body["abstained"] is True
        assert "nằm ngoài phần sgk" in out_body["text"].lower()


# ---------------------------------------------------------------------------
# Week 2 TV5 Additions: Dataset Integrity & Extended API E2E Checks
# ---------------------------------------------------------------------------


def test_test_cases_dataset_covers_v4_scope_and_disjoint_splits():
    from evaluation.run_benchmark import load_test_cases

    cases = load_test_cases()
    profiles = {row["profile_id"]: row["profile"] for row in cases["profiles"]}
    assert {"A", "B", "C", "A_90", "B_90", "C_90"}.issubset(profiles.keys())
    assert profiles["A"]["support_pct"] == 60
    assert profiles["B"]["standard_pct"] == 50
    assert profiles["C"]["extension_pct"] == 60

    lessons = cases["lessons"]
    main_lessons = [row for row in lessons if not row["is_review"] and row["periods"] == 1]
    review_lessons = [row for row in lessons if row["is_review"]]
    multi_period = [row for row in lessons if row["periods"] == 2 and row["duration_min"] == 90]

    assert len(main_lessons) == 16
    assert {row["chapter"] for row in main_lessons} == {"I", "II", "V", "VI", "VIII", "IX"}
    assert len(review_lessons) == 6
    assert len(multi_period) >= 3

    pilot_ids = {row["lesson_id"] for row in main_lessons if row["split"] == "pilot"}
    main_split_ids = {row["lesson_id"] for row in main_lessons if row["split"] == "main"}
    fallback_ids = {row["lesson_id"] for row in main_lessons if row["in_fallback"]}
    assert len(pilot_ids) == 3
    assert len(main_split_ids) == 8
    assert pilot_ids.isdisjoint(main_split_ids)
    assert len(fallback_ids) == 5
    assert fallback_ids.issubset(main_split_ids)

    # All generated draft objectives must stay marked 'draft'
    for row in lessons:
        assert all(obj["status"] == "draft" for obj in row["objectives"])

    qa = cases["qa"]
    in_scope = [row for row in qa if row["qa_type"] == "in_scope"]
    out_of_scope = [row for row in qa if row["qa_type"] == "out_of_scope"]
    ambiguous = [row for row in qa if row["qa_type"] == "ambiguous"]
    follow_up = [row for row in qa if row["qa_type"] == "follow_up"]

    assert len(in_scope) == 24
    for ch in ("I", "II", "V", "VI", "VIII", "IX"):
        assert sum(1 for row in in_scope if row["chapter"] == ch) == 4
    assert len(out_of_scope) >= 4 and all(row["expected_abstain"] is True for row in out_of_scope)
    assert len(ambiguous) >= 3
    assert len(follow_up) >= 3 and all(row.get("conversation_history") for row in follow_up)
    assert len(cases["ui_scenarios"]) >= 7


def test_patch_activity_preserves_other_activities_and_supports_rollback():
    from backend import exporter

    with TestClient(app) as client:
        v1 = client.post("/api/plans", json=PROFILES["A"]).json()
        v2 = client.patch(
            f"/api/plans/{v1['id']}/activities/warmup",
            json={"description": "Ôn lại tọa độ điểm trên trục Oxy bằng 2 ví dụ trực quan."},
        ).json()

        # Other activities remain 100% unchanged (0% out-of-patch mutation)
        assert v2["activities"][0]["description"].startswith("Ôn lại tọa độ điểm")
        assert v2["activities"][1:] == v1["activities"][1:]

        # Rollback: original v1 remains immutable & exportable without leaking teacher answers in student mode
        v1_fetched = client.get(f"/api/plans/{v1['id']}")
        assert v1_fetched.status_code == 200
        assert v1_fetched.json()["activities"][0]["description"] == v1["activities"][0]["description"]

        student_md = exporter.export_plan(LessonPlan.model_validate(v2), fmt="md", include_answers=False)
        assert isinstance(student_md, str)
        assert is_hidden(v2["answer"], student_md)
        assert "Đáp án dành cho giáo viên" not in student_md


def test_the_edit_form_can_rename_an_activity():
    with TestClient(app) as client:
        v1 = client.post("/api/plans", json=PROFILES["A"]).json()
        before = v1["activities"][0]
        # The same fields as the edit form on the web page.
        edit = {
            "title": "Ôn nhanh tọa độ điểm",
            "minutes": before["minutes"],
            "description": before["description"],
            "teacher_action": "Giao việc cho từng bàn.",
            "student_action": "Làm bài theo cặp.",
            "expected_product": before["expected_product"],
        }
        response = client.patch(f"/api/plans/{v1['id']}/activities/{before['id']}", json=edit)
        assert response.status_code == 200, response.text
        after = response.json()["activities"][0]
        assert {key: after[key] for key in edit} == edit
        assert response.json()["activities"][1:] == v1["activities"][1:]
        assert client.patch(f"/api/plans/{v1['id']}/activities/{before['id']}", json={"title": "  "}).status_code == 422


def test_api_returns_404_for_missing_plan_and_422_for_empty_patch():
    with TestClient(app) as client:
        assert client.get("/api/plans/does-not-exist").status_code == 404
        v1 = client.post("/api/plans", json=PROFILES["B"]).json()
        assert (
            client.patch(f"/api/plans/{v1['id']}/activities/practice", json={}).status_code == 422
        )


# ---------------------------------------------------------------------------
# Week 3 TV5 Additions: Full 22-Lesson Smoke, DOCX/PDF/MD Export & Chat-Edit E2E
# ---------------------------------------------------------------------------


def test_week3_smoke_all_22_lessons_and_90min_api_creation():
    """Smoke-test all 16 core lessons + 6 chapter reviews + 90-min profiles through POST /api/plans."""
    from backend.ingest import DEFAULT_SYLLABUS_PATH, load_syllabus

    syllabus = load_syllabus(DEFAULT_SYLLABUS_PATH)
    assert len(syllabus) == 22

    with TestClient(app) as client:
        for lesson_id, entry in syllabus.items():
            prof = PROFILES["C"] if lesson_id in ("B04", "B16", "B27") else PROFILES["B"]
            res = client.post("/api/plans", json={**prof, "lesson_id": lesson_id})
            assert res.status_code == 201, f"Failed creating plan for {lesson_id}: {res.text}"
            plan = LessonPlan.model_validate(res.json())
            assert plan.lesson_id == lesson_id
            assert sum(act.minutes for act in plan.activities) <= prof["duration_min"]
            # Ensure zero future-lesson chunk leakage via chunk lesson_order
            allowed_orders = {
                lid for lid, e in syllabus.items() if e.lesson_order <= entry.lesson_order
            }
            for cid in plan.source_chunk_ids:
                # Extract Bxx or Cxx_REV token if standard format
                parts = cid.split("_")
                if len(parts) >= 2 and parts[1].startswith("B"):
                    assert parts[1] in allowed_orders, f"Future leak {cid} in {lesson_id}"
            practice = next((a for a in plan.activities if a.tiers), None)
            assert practice is not None
            assert {t.tier for t in practice.tiers} == {"support", "standard", "extension"}


def test_week3_export_docx_pdf_md_integrity_and_zero_student_answer_leakage():
    """Verify MD, DOCX, and PDF exports open cleanly and never leak answers in student mode."""
    import io
    import zipfile

    import pymupdf
    from docx import Document

    with TestClient(app) as client:
        created = client.post("/api/plans", json={**PROFILES["B"], "lesson_id": "B16"})
        assert created.status_code == 201
        plan = created.json()
        plan_id = plan["id"]

        # 1. Markdown
        md_teacher = client.get(f"/api/plans/{plan_id}/export?fmt=md&include_answers=true")
        md_student = client.get(f"/api/plans/{plan_id}/export?fmt=md&include_answers=false")
        assert md_teacher.status_code == 200 and md_student.status_code == 200
        assert plan["answer"] in md_teacher.text
        assert is_hidden(plan["answer"], md_student.text)

        # 2. DOCX
        docx_teacher = client.get(f"/api/plans/{plan_id}/export?fmt=docx&include_answers=true")
        docx_student = client.get(f"/api/plans/{plan_id}/export?fmt=docx&include_answers=false")
        assert docx_teacher.status_code == 200 and docx_student.status_code == 200
        teacher_doc = Document(io.BytesIO(docx_teacher.content))
        teacher_text = "\n".join(p.text for p in teacher_doc.paragraphs)
        assert plan["title"] in teacher_text
        assert shown(plan["answer"]) in teacher_text

        with zipfile.ZipFile(io.BytesIO(docx_student.content), "r") as zf:
            student_xml = zf.read("word/document.xml").decode("utf-8")
        assert is_hidden(plan["answer"], student_xml)
        assert "đáp án" not in student_xml.lower()

        # 3. PDF (P1)
        pdf_teacher = client.get(f"/api/plans/{plan_id}/export?fmt=pdf&include_answers=true")
        pdf_student = client.get(f"/api/plans/{plan_id}/export?fmt=pdf&include_answers=false")
        assert pdf_teacher.status_code == 200 and pdf_student.status_code == 200
        assert pdf_teacher.content.startswith(b"%PDF-") and pdf_student.content.startswith(b"%PDF-")
        pdf_doc = pymupdf.open(stream=pdf_student.content, filetype="pdf")
        try:
            student_pdf_text = "\n".join(page.get_text() for page in pdf_doc)
        finally:
            pdf_doc.close()
        assert is_hidden(plan["answer"], student_pdf_text)
        assert "đáp án" not in student_pdf_text.lower()


def test_week3_chat_edit_replan_audit_and_qa_abstention_e2e():
    """Verify chat-edit local vs replan confirmation, version history, and out-of-scope Q&A abstention."""
    with TestClient(app) as client:
        # Syllabus & direct chunk viewer
        syl_res = client.get("/api/syllabus")
        assert syl_res.status_code == 200 and len(syl_res.json()) == 22
        chk_res = client.get("/api/chunks/T2_B26_THM01")
        assert chk_res.status_code == 200 and chk_res.json()["printed_page"] == 80

        v1 = client.post("/api/plans", json={**PROFILES["B"], "lesson_id": "B26"}).json()

        # Local chat-edit mutates only target activity
        local = client.post(
            f"/api/plans/{v1['id']}/chat-edit",
            json={"text": "Thêm ví dụ tung xúc xắc trực quan ở phần luyện tập phân hóa"},
        )
        assert local.status_code == 200
        local_body = local.json()
        assert local_body["action"] == "edit_activity"
        assert local_body["plan"]["version"] == 2
        assert local_body["plan"]["activities"][0] == v1["activities"][0]

        # Global change asks confirmation first, then replans when confirm_replan=True
        replan_ask = client.post(
            f"/api/plans/{local_body['plan']['id']}/chat-edit",
            json={"text": "Đổi sang 90 phút và đổi sang Bài 27", "lesson_id": "B27", "profile": PROFILES["C"]},
        )
        assert replan_ask.status_code == 200
        assert replan_ask.json()["action"] == "replan"
        assert replan_ask.json()["requires_confirmation"] is True

        replan_go = client.post(
            f"/api/plans/{local_body['plan']['id']}/chat-edit",
            json={
                "text": "Đổi sang 90 phút và đổi sang Bài 27",
                "lesson_id": "B27",
                "profile": PROFILES["C"],
                "confirm_replan": True,
            },
        )
        assert replan_go.status_code == 200
        assert replan_go.json()["plan"]["lesson_id"] == "B27"
        assert replan_go.json()["plan"]["version"] == 3

        # Out-of-scope Q&A abstention across Geometry / Calculus / Bayes
        for oos_q in (
            "Phát biểu hệ thức lượng trong tam giác?",
            "Công thức tích vô hướng hai vectơ là gì?",
            "Tính tích phân của x^2 trên [0; 2]",
            "Áp dụng công thức Bayes để tính P(A|B)",
        ):
            qa_res = client.post("/api/qa", json={"text": oos_q})
            assert qa_res.status_code == 200
            body = qa_res.json()
            assert body["abstained"] is True
            assert body["source"] is None
            assert body["citations"] == []


def test_week4_packaging_ci_and_security_hygiene_checklist():
    """Week 4 Section 16 Checklist: Dockerfile, .dockerignore, CI workflow, .env.example & README hygiene."""
    from pathlib import Path

    repo_root = Path(__file__).resolve().parents[1]

    dockerfile = (repo_root / "Dockerfile").read_text(encoding="utf-8")
    assert "FROM node:22-alpine" in dockerfile
    assert "FROM python:3.12-slim" in dockerfile
    assert "USER appuser" in dockerfile
    assert "HEALTHCHECK" in dockerfile
    assert "uvicorn" in dockerfile and "backend.api:app" in dockerfile

    dockerignore = (repo_root / ".dockerignore").read_text(encoding="utf-8")
    assert ".env" in dockerignore
    assert "data/raw_pdfs" in dockerignore
    assert "outputs" in dockerignore

    ci_yml = (repo_root / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "pytest" in ci_yml
    assert "evaluation.run_benchmark" in ci_yml
    assert "--mode heldout" in ci_yml
    assert "npm --prefix frontend ci" in ci_yml
    assert "npm --prefix frontend run build" in ci_yml

    env_example = (repo_root / ".env.example").read_text(encoding="utf-8")
    for secret_key in ("LLM_API_KEY=", "BENCHMARK_LLM_API_KEY=", "EMBEDDING_API_KEY=", "JUDGE_LLM_API_KEY="):
        assert secret_key in env_example
        line = next(ln for ln in env_example.splitlines() if ln.startswith(secret_key))
        assert line.split("=", 1)[1].strip() == "", f"Secret leaked in .env.example: {secret_key}"

    readme = (repo_root / "README.md").read_text(encoding="utf-8")
    for required_section in ("Dockerfile", ".github/workflows/ci.yml", "--mode heldout"):
        assert required_section in readme



