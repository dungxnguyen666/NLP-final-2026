"""Week 2 TV4 API integration tests: syllabus, direct chunk viewer, DOCX export, chat-edit, rollback, QA."""

from __future__ import annotations

import io
import zipfile

from docx import Document
from fastapi.testclient import TestClient

from backend.api import app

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
        assert sum(act["minutes"] for act in plan["activities"]) == 45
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
        assert plan["answer"] not in raw_xml
        for tier_task in practice["tiers"]:
            assert tier_task["answer"] not in raw_xml
        assert "đáp án" not in raw_xml.lower()

        # PDF returns clean 501 P1 notice
        pdf_res = client.get(f"/api/plans/{plan['id']}/export?fmt=pdf")
        assert pdf_res.status_code == 501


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
