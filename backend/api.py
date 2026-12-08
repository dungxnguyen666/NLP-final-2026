"""Serve the React workspace and its same-origin JSON API."""

import re
from pathlib import Path
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from .exporter import export_markdown
from .graph import build_demo_plan
from .patching import edit_activity
from .qa import answer_demo_question
from .schemas import ActivityPatch, ClassroomProfile, LessonPlan, Question
from .storage import PlanHistory

FRONTEND_DIST = Path(__file__).resolve().parents[1] / "frontend" / "dist"
app = FastAPI(title="Soạn Toán")
app.mount("/assets", StaticFiles(directory=FRONTEND_DIST / "assets", check_dir=False), name="assets")

history = PlanHistory()
sample = build_demo_plan(ClassroomProfile(
    duration_min=45, class_size=40, support_pct=30, standard_pct=50, extension_pct=20,
    equipment="Bảng và máy chiếu",
), sample=True)


def session_id(request: Request, response: Response) -> str:
    session = request.cookies.get("soan_toan_session", "")
    if re.fullmatch(r"[0-9a-f]{32}", session):
        return session
    session = uuid4().hex
    response.set_cookie("soan_toan_session", session, httponly=True, samesite="lax")
    return session


def get_plan(session: str, plan_id: str) -> LessonPlan:
    if plan_id == "sample":
        return sample
    plan = history.get(session, plan_id)
    if plan is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy phiên bản giáo án.")
    return plan


@app.get("/", include_in_schema=False)
def index():
    entry = FRONTEND_DIST / "index.html"
    if not entry.is_file():
        return PlainTextResponse(
            "Chưa có bản build React. Chạy npm --prefix frontend run build từ thư mục gốc.",
            status_code=503,
        )
    return FileResponse(entry)


@app.get("/api/plans", response_model=list[LessonPlan])
def list_plans(request: Request, response: Response):
    return history.list(session_id(request, response))


@app.post("/api/plans", response_model=LessonPlan, status_code=201)
def create_plan(profile: ClassroomProfile, request: Request, response: Response):
    return history.save(session_id(request, response), build_demo_plan(profile))


@app.get("/api/plans/{plan_id}", response_model=LessonPlan)
def read_plan(plan_id: str, request: Request, response: Response):
    return get_plan(session_id(request, response), plan_id)


@app.patch("/api/plans/{plan_id}/activities/{activity_id}", response_model=LessonPlan)
def patch_activity(plan_id: str, activity_id: str, patch: ActivityPatch, request: Request, response: Response):
    session = session_id(request, response)
    plan = get_plan(session, plan_id)
    try:
        updated = edit_activity(plan, activity_id, patch)
    except KeyError:
        raise HTTPException(status_code=404, detail="Không tìm thấy hoạt động.") from None
    return history.save(session, updated)


@app.get("/api/plans/{plan_id}/markdown", response_class=PlainTextResponse)
def download_markdown(plan_id: str, request: Request):
    plan = get_plan(request.cookies.get("soan_toan_session", ""), plan_id)
    return PlainTextResponse(
        export_markdown(plan),
        headers={"Content-Disposition": f'attachment; filename="Toan10_B16_v{plan.version}.md"'},
    )


@app.post("/api/qa")
def ask(question: Question):
    return answer_demo_question(question.text)
