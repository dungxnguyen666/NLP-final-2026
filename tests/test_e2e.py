"""End-to-end API smoke & regression tests for the Step 0 baseline."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend.api import app
from backend.schemas import SCHEMA_VERSION, LessonPlan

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
    assert sum(activity.minutes for activity in plan.activities) == PROFILES[profile_name]["duration_min"]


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
        markdown = owner.get(f"/api/plans/{plan_v2['id']}/markdown")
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
        assert "chưa đủ" in out_body["text"].lower()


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
        assert v2["answer"] not in student_md
        assert "Đáp án dành cho giáo viên" not in student_md


def test_api_returns_404_for_missing_plan_and_422_for_empty_patch():
    with TestClient(app) as client:
        assert client.get("/api/plans/does-not-exist").status_code == 404
        v1 = client.post("/api/plans", json=PROFILES["B"]).json()
        assert (
            client.patch(f"/api/plans/{v1['id']}/activities/practice", json={}).status_code == 422
        )

