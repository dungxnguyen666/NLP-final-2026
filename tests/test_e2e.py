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
