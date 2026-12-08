"""DOCX, Markdown, and PDF export from lesson-plan data."""

from .schemas import LessonPlan


def export_markdown(plan: LessonPlan) -> str:
    lines = [
        f"# {plan.title}", "", plan.source, "",
        f"{plan.profile.duration_min} phút · {plan.profile.class_size} học sinh", "",
        "## Mục tiêu", "", *(f"- {objective}" for objective in plan.objectives), "",
        "## Tiến trình",
    ]
    for activity in plan.activities:
        lines.extend([
            "", f"### {activity.phase} — {activity.title} ({activity.minutes} phút)",
            "", activity.description,
        ])
    lines.extend(["", "## Phiếu phân hóa", "", *(f"- {task}" for task in plan.worksheet), "",
                  "## Đáp án dành cho giáo viên", "", plan.answer, ""])
    return "\n".join(lines)
