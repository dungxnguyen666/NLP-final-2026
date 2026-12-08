"""Shared Pydantic contracts and workflow state."""

from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints, model_validator


class ClassroomProfile(BaseModel):
    duration_min: int = Field(ge=30, le=120)
    class_size: int = Field(ge=1, le=100)
    support_pct: int = Field(ge=0, le=100)
    standard_pct: int = Field(ge=0, le=100)
    extension_pct: int = Field(ge=0, le=100)
    equipment: str = Field(max_length=100)
    learning_gap: str = Field(default="", max_length=350)

    @model_validator(mode="after")
    def check_percentages(self):
        if self.support_pct + self.standard_pct + self.extension_pct != 100:
            raise ValueError("Tổng tỷ lệ ba nhóm học sinh phải bằng 100%.")
        return self


class Activity(BaseModel):
    id: str
    phase: str
    title: str
    minutes: int
    description: str


class LessonPlan(BaseModel):
    id: str
    title: str
    source: str
    profile: ClassroomProfile
    objectives: list[str]
    activities: list[Activity]
    worksheet: list[str]
    answer: str
    version: int = 0
    parent_id: str | None = None
    lesson_id: str | None = None


class ActivityPatch(BaseModel):
    description: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=900)]


class Question(BaseModel):
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


Identifier = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


class RoutingRequest(BaseModel):
    mode: Literal["qa", "create", "edit", "free"] = "free"
    text: Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)] = ""
    plan_id: Identifier | None = None
    activity_id: Identifier | None = None
    lesson_id: Identifier | None = None
    objectives: list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=350)]] | None = Field(
        default=None, max_length=20,
    )
    profile: ClassroomProfile | None = None


class RouteDecision(BaseModel):
    action: Literal["qa", "create", "edit_activity", "replan", "clarify"]
    activity_id: str | None = None
    message: str | None = None
