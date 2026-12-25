"""Shared Pydantic v2 data contracts and workflow state (Step 0 baseline)."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from fractions import Fraction
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    ValidatorFunctionWrapHandler,
    WrapValidator,
    field_validator,
    model_validator,
)

from .bloom import normalize_bloom_level

SCHEMA_VERSION = "4.0.0"

Identifier = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
NonEmptyText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
# Models write "" for an optional ID they have no value for. Rejecting it would throw away a valid answer.
ModelOptionalIdentifier = Annotated[
    Identifier | None,
    BeforeValidator(lambda value: None if isinstance(value, str) and not value.strip() else value),
]
NumberLike = int | float | str

BlockType = Literal[
    "definition",
    "theorem",
    "worked_example",
    "activity",
    "exercise",
    "table",
    "figure",
    "review_note",
]
TrackType = Literal["algebra", "statistics", "probability"]
ObjectiveStatus = Literal["draft", "reviewed", "confirmed"]
TierName = Literal["support", "standard", "extension"]
BloomLevel = Literal["remember", "understand", "apply", "analyze", "evaluate", "create"]
Severity = Literal["critical", "major", "minor"]
IssueSource = Literal["validator", "math_verifier", "critic"]
VerificationStatus = Literal["PASS", "FAIL", "UNSUPPORTED", "ERROR"]
ReviewStatus = Literal["DRAFT", "VERIFIED", "NEEDS_REVIEW"]
GraphStatus = Literal["PENDING", "RUNNING", "VERIFIED", "NEEDS_REVIEW", "FAILED"]
ExportFormat = Literal["md", "docx", "pdf"]
PerspectiveName = Literal["support", "standard", "extension", "teacher"]


def _parse_rational(value: NumberLike) -> Fraction:
    """Validate that a numeric parameter is a plain finite number or rational string."""
    if isinstance(value, bool):
        raise ValueError("Boolean is not a valid numeric value.")
    if isinstance(value, int):
        return Fraction(value)
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            raise ValueError("Numeric parameter must be finite.")
        return Fraction(str(value))
    if isinstance(value, str):
        text = value.strip()
        if not text:
            raise ValueError("Numeric string cannot be empty.")
        try:
            return Fraction(text)
        except ValueError as exc:
            raise ValueError(f"Invalid rational number: {value!r}") from exc
    raise ValueError(f"Unsupported numeric type: {type(value).__name__}")


# ---------------------------------------------------------------------------
# 1. Textbook Chunks, Syllabus & Scoped RAG Context
# ---------------------------------------------------------------------------


class TextbookChunk(BaseModel):
    chunk_id: Identifier
    volume: Literal[1, 2]
    chapter: Identifier
    lesson_id: Identifier
    lesson_order: int = Field(ge=1)
    block_type: BlockType
    printed_page: int | None = Field(default=None, ge=1)
    pdf_page_index: int | None = Field(default=None, ge=0)
    content_md: NonEmptyText
    asset_ids: list[Identifier] = Field(default_factory=list)
    linked_chunk_ids: list[Identifier] = Field(default_factory=list)


class SyllabusObjective(BaseModel):
    id: Identifier
    text: NonEmptyText
    status: ObjectiveStatus = "draft"


class LessonSyllabus(BaseModel):
    lesson_id: Identifier
    volume: Literal[1, 2]
    chapter: Identifier
    track: TrackType
    lesson_order: int = Field(ge=1)
    title: NonEmptyText
    objectives: list[SyllabusObjective] = Field(default_factory=list)
    prerequisite_lessons: list[Identifier] = Field(default_factory=list)
    prerequisite_concepts: list[NonEmptyText] = Field(default_factory=list)
    common_misconceptions: list[NonEmptyText] = Field(default_factory=list)
    forbidden_future_concepts: list[NonEmptyText] = Field(default_factory=list)


class RetrievedContext(BaseModel):
    lesson_id: Identifier
    current_lesson_chunks: list[TextbookChunk] = Field(default_factory=list)
    background_chunks: list[TextbookChunk] = Field(default_factory=list)
    allowed_lesson_ids: list[Identifier] = Field(default_factory=list)
    token_budget: int = Field(default=4000, gt=0)
    truncated: bool = False
    scope_note: str = ""

    def all_chunks(self) -> list[TextbookChunk]:
        return [*self.current_lesson_chunks, *self.background_chunks]

    def all_chunk_ids(self) -> set[str]:
        return {chunk.chunk_id for chunk in self.all_chunks()}


# ---------------------------------------------------------------------------
# 2. Math Verification Contracts (Whitelisted Discriminated Union)
# ---------------------------------------------------------------------------


class QuadraticVertexSpec(BaseModel):
    """P0: Vertex (h, k) of y = a*x^2 + b*x + c with a != 0."""

    problem_type: Literal["quadratic_vertex"] = "quadratic_vertex"
    a: NumberLike
    b: NumberLike
    c: NumberLike
    expected_x: NumberLike
    expected_y: NumberLike

    @field_validator("a", "b", "c", "expected_x", "expected_y")
    @classmethod
    def validate_numbers(cls, value: NumberLike) -> NumberLike:
        _parse_rational(value)
        return value

    @model_validator(mode="after")
    def validate_nonzero_a(self) -> QuadraticVertexSpec:
        if _parse_rational(self.a) == 0:
            raise ValueError("Coefficient 'a' must be non-zero for a quadratic function.")
        return self


class QuadraticRootsSpec(BaseModel):
    """P0: Real root set of a*x^2 + b*x + c = 0 with a != 0."""

    problem_type: Literal["quadratic_roots"] = "quadratic_roots"
    a: NumberLike
    b: NumberLike
    c: NumberLike
    expected_roots: list[NumberLike] = Field(default_factory=list)

    @field_validator("a", "b", "c")
    @classmethod
    def validate_coeffs(cls, value: NumberLike) -> NumberLike:
        _parse_rational(value)
        return value

    @field_validator("expected_roots")
    @classmethod
    def validate_roots(cls, values: list[NumberLike]) -> list[NumberLike]:
        for value in values:
            _parse_rational(value)
        return values

    @model_validator(mode="after")
    def validate_nonzero_a(self) -> QuadraticRootsSpec:
        if _parse_rational(self.a) == 0:
            raise ValueError("Coefficient 'a' must be non-zero for a quadratic equation.")
        return self


class CombinatoricsSpec(BaseModel):
    """P0: Combinations C(n, k), arrangements A(n, k), or permutations P(n)."""

    problem_type: Literal["combinatorics"] = "combinatorics"
    operation: Literal["C", "A", "P"]
    n: int = Field(ge=0, le=100)
    k: int | None = Field(default=None, ge=0, le=100)
    expected_value: int = Field(ge=0)

    @model_validator(mode="after")
    def validate_nk(self) -> CombinatoricsSpec:
        if self.operation in ("C", "A"):
            if self.k is None:
                raise ValueError(f"Operation '{self.operation}' requires 'k'.")
            if self.k > self.n:
                raise ValueError("'k' must be less than or equal to 'n'.")
        elif self.k is not None and self.k != self.n:
            raise ValueError("For permutation 'P', 'k' must be omitted or equal to 'n'.")
        return self


# Digits, basic operators and the counting functions C(n,k), A(n,k), P(n). Nothing else can be evaluated.
NUMERIC_EXPRESSION_PATTERN = (
    r"^(?:[0-9+\-*/().\s]|[CA]\(\s*[0-9]{1,3}\s*,\s*[0-9]{1,3}\s*\)|P\(\s*[0-9]{1,3}\s*\))+$"
)
_LATEX_COUNT_RE = re.compile(r"([CA])\s*(?:_\{?(\d+)\}?\s*\^\{?(\d+)\}?|\^\{?(\d+)\}?\s*_\{?(\d+)\}?)")


def _plain_numeric_expression(value: Any) -> Any:
    """Rewrite textbook notation (LaTeX C_n^k, n!, times signs) into the form the verifier evaluates."""
    if not isinstance(value, str):
        return value
    text = _LATEX_COUNT_RE.sub(
        lambda m: f"{m.group(1)}({m.group(2) or m.group(5)},{m.group(3) or m.group(4)})", value.replace("$", ""),
    )
    text = re.sub(r"P_\{?(\d+)\}?", r"P(\1)", text)
    text = re.sub(r"(?<![\d.])(\d{1,3})\s*!", r"P(\1)", text)
    return re.sub(r"\\times|\\cdot|×|·", "*", text)


class NumericExpressionSpec(BaseModel):
    """P0: Restricted arithmetic over numbers, basic operators and C(n,k), A(n,k), P(n) (no variables)."""

    problem_type: Literal["numeric_expression"] = "numeric_expression"
    expression: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True,
            min_length=1,
            max_length=120,
            pattern=NUMERIC_EXPRESSION_PATTERN,
        ),
        BeforeValidator(_plain_numeric_expression),
    ]
    expected_value: NumberLike

    @field_validator("expected_value")
    @classmethod
    def validate_expected(cls, value: NumberLike) -> NumberLike:
        _parse_rational(value)
        return value


class FiniteSetSpec(BaseModel):
    """P1: Set operations over finite discrete sets."""

    problem_type: Literal["finite_set"] = "finite_set"
    operation: Literal["union", "intersection", "difference"]
    set_a: list[int | str]
    set_b: list[int | str]
    expected_set: list[int | str]


class BinomialTermSpec(BaseModel):
    """P1: Coefficient of the k-th term in (coeff_a * x + coeff_b)^n."""

    problem_type: Literal["binomial_term"] = "binomial_term"
    n: int = Field(ge=0, le=20)
    k: int = Field(ge=0, le=20)
    coeff_a: NumberLike = 1
    coeff_b: NumberLike = 1
    expected_coeff: NumberLike

    @field_validator("coeff_a", "coeff_b", "expected_coeff")
    @classmethod
    def validate_numbers(cls, value: NumberLike) -> NumberLike:
        _parse_rational(value)
        return value

    @model_validator(mode="after")
    def validate_kn(self) -> BinomialTermSpec:
        if self.k > self.n:
            raise ValueError("'k' must be less than or equal to 'n'.")
        return self


class SampleStatsSpec(BaseModel):
    """P1: Mean or median of a non-empty numeric sample."""

    problem_type: Literal["sample_stats"] = "sample_stats"
    values: list[NumberLike] = Field(min_length=1)
    metric: Literal["mean", "median"]
    expected_value: NumberLike

    @field_validator("values")
    @classmethod
    def validate_values(cls, values: list[NumberLike]) -> list[NumberLike]:
        for value in values:
            _parse_rational(value)
        return values

    @field_validator("expected_value")
    @classmethod
    def validate_expected(cls, value: NumberLike) -> NumberLike:
        _parse_rational(value)
        return value


class ClassicalProbabilitySpec(BaseModel):
    """P1: Classical finite probability favorable / total."""

    problem_type: Literal["classical_probability"] = "classical_probability"
    favorable: int = Field(ge=0)
    total: int = Field(gt=0)
    expected_probability: NumberLike

    @field_validator("expected_probability")
    @classmethod
    def validate_prob(cls, value: NumberLike) -> NumberLike:
        prob = _parse_rational(value)
        if not (0 <= prob <= 1):
            raise ValueError("Probability must lie in [0, 1].")
        return value

    @model_validator(mode="after")
    def validate_counts(self) -> ClassicalProbabilitySpec:
        if self.favorable > self.total:
            raise ValueError("'favorable' outcomes cannot exceed 'total' outcomes.")
        return self


class LinearInequalityPointSpec(BaseModel):
    """P1: Test whether point (x, y) satisfies a*x + b*y <relation> c."""

    problem_type: Literal["linear_inequality_point"] = "linear_inequality_point"
    a: NumberLike
    b: NumberLike
    c: NumberLike
    relation: Literal["<", "<=", ">", ">="]
    x: NumberLike
    y: NumberLike
    expected_in_region: bool

    @field_validator("a", "b", "c", "x", "y")
    @classmethod
    def validate_numbers(cls, value: NumberLike) -> NumberLike:
        _parse_rational(value)
        return value


MathVerificationSpec = Annotated[
    QuadraticVertexSpec
    | QuadraticRootsSpec
    | CombinatoricsSpec
    | NumericExpressionSpec
    | FiniteSetSpec
    | BinomialTermSpec
    | SampleStatsSpec
    | ClassicalProbabilitySpec
    | LinearInequalityPointSpec,
    Field(discriminator="problem_type"),
]


class MathVerificationResult(BaseModel):
    status: VerificationStatus
    problem_type: str
    activity_id: str | None = None
    tier: TierName | None = None
    computed_answer: Any = None
    expected_answer: Any = None
    reason: str = ""
    elapsed_ms: float = Field(default=0.0, ge=0.0)


# ---------------------------------------------------------------------------
# 3. Classroom Profile, Differentiated Tasks, Curriculum Spec & Lesson Plan
# ---------------------------------------------------------------------------


class ClassroomProfile(BaseModel):
    duration_min: int = Field(ge=30, le=120)
    class_size: int = Field(ge=1, le=100)
    support_pct: int = Field(ge=0, le=100)
    standard_pct: int = Field(ge=0, le=100)
    extension_pct: int = Field(ge=0, le=100)
    equipment: str = Field(default="Bảng lớp", max_length=100)
    learning_gap: str = Field(default="", max_length=350)
    learning_gaps: list[Annotated[str, StringConstraints(max_length=350)]] = Field(default_factory=list, max_length=12)
    equipment_items: list[Annotated[str, StringConstraints(max_length=100)]] = Field(default_factory=list, max_length=12)

    @model_validator(mode="after")
    def check_percentages(self) -> ClassroomProfile:
        if self.support_pct + self.standard_pct + self.extension_pct != 100:
            raise ValueError("Tổng tỷ lệ ba nhóm học sinh phải bằng 100%.")
        return self

    @property
    def effective_learning_gaps(self) -> list[str]:
        if self.learning_gaps:
            return [item.strip() for item in self.learning_gaps if item.strip()]
        if self.learning_gap.strip():
            return [self.learning_gap.strip()]
        return []

    @property
    def effective_equipment(self) -> list[str]:
        if self.equipment_items:
            return [item.strip() for item in self.equipment_items if item.strip()]
        if self.equipment.strip():
            return [self.equipment.strip()]
        return []


def _drop_unreadable_check(value: Any, validate: ValidatorFunctionWrapHandler) -> Any:
    """Treat a malformed optional math check as missing, so it is reported for review instead of losing the lesson."""
    try:
        return validate(value)
    except ValidationError:
        return None


class TierTask(BaseModel):
    tier: TierName
    bloom_level: BloomLevel | None = None
    task: NonEmptyText
    hints: list[str] = Field(default_factory=list)
    expected_product: str = ""
    answer: NonEmptyText
    source_chunk_ids: list[Identifier] = Field(default_factory=list)
    verification: Annotated[MathVerificationSpec | None, WrapValidator(_drop_unreadable_check)] = None

    @field_validator("bloom_level", mode="before")
    @classmethod
    def _normalize_bloom(cls, value: Any) -> Any:
        return normalize_bloom_level(value)


class BloomAssessmentItem(BaseModel):
    """Single Bloom-tagged diagnostic pre-check or exit-ticket question (0 PII)."""

    id: Identifier
    bloom_level: BloomLevel = "understand"
    question: NonEmptyText
    options: list[NonEmptyText] = Field(default_factory=list)
    answer: NonEmptyText
    misconception_target: str = ""
    source_chunk_ids: list[Identifier] = Field(default_factory=list)

    @field_validator("bloom_level", mode="before")
    @classmethod
    def _normalize_bloom(cls, value: Any) -> Any:
        normalized = normalize_bloom_level(value)
        return "understand" if normalized is None else normalized


class DiagnosticQuiz(BaseModel):
    """Quick 5-minute class pre-check generated from prerequisites and misconceptions."""

    lesson_id: Identifier
    lesson_title: NonEmptyText
    duration_min: int = Field(default=5, ge=3, le=15)
    questions: list[BloomAssessmentItem] = Field(default_factory=list)
    source_mode: Literal["llm", "deterministic"] = "deterministic"


class DiagnosticCalibrationRequest(BaseModel):
    """Aggregated zero-PII class counts used to auto-compute tier ratios and gaps."""

    lesson_id: Identifier
    low_count: int = Field(ge=0, le=100)
    mid_count: int = Field(ge=0, le=100)
    high_count: int = Field(ge=0, le=100)
    missed_misconceptions: list[Annotated[str, StringConstraints(max_length=1000)]] = Field(default_factory=list, max_length=12)
    missed_question_labels: list[Annotated[str, StringConstraints(max_length=1000)]] = Field(default_factory=list, max_length=12)

    @model_validator(mode="after")
    def validate_total_count(self) -> DiagnosticCalibrationRequest:
        total = self.low_count + self.mid_count + self.high_count
        if total < 1 or total > 100:
            raise ValueError("Tổng số học sinh phải nằm trong khoảng từ 1 đến 100.")
        return self


class DiagnosticCalibrationResult(BaseModel):
    class_size: int
    support_pct: int
    standard_pct: int
    extension_pct: int
    suggested_learning_gaps: list[str] = Field(default_factory=list)
    learning_gap_text: str = ""
    bloom_readiness_summary: str = ""


# The curriculum step works with these keys; teachers must see the Vietnamese names of Công văn 5512.
_PHASE_NAMES = {
    "warmup": "Khởi động",
    "theory": "Hình thành kiến thức",
    "practice": "Luyện tập",
    "application": "Vận dụng",
    "review": "Củng cố",
}


class Activity(BaseModel):
    id: Identifier
    phase: NonEmptyText
    title: NonEmptyText
    minutes: int = Field(gt=0)
    description: str = ""
    objective_ids: list[Identifier] = Field(default_factory=list)
    source_chunk_ids: list[Identifier] = Field(default_factory=list)
    teacher_action: str = ""
    student_action: str = ""
    expected_product: str = ""
    shared_core: str | None = None
    tiers: list[TierTask] = Field(default_factory=list)

    @field_validator("phase", mode="after")
    @classmethod
    def _vietnamese_phase(cls, value: str) -> str:
        return _PHASE_NAMES.get(value.strip().casefold().replace("-", "").replace("_", ""), value)

    @property
    def activity_id(self) -> str:
        return self.id

    @property
    def duration_min(self) -> int:
        return self.minutes


class CurriculumSpec(BaseModel):
    schema_version: str = SCHEMA_VERSION
    lesson_id: Identifier
    title: NonEmptyText
    periods: int = Field(default=1, ge=1, le=6)
    duration_min: int = Field(gt=0)
    buffer_min: int = Field(ge=0)
    confirmed_objectives: list[SyllabusObjective] = Field(default_factory=list)
    prerequisite_summary: list[str] = Field(default_factory=list)
    allowed_chunk_ids: list[Identifier] = Field(default_factory=list)
    forbidden_concepts: list[str] = Field(default_factory=list)
    time_allocation: dict[str, int] = Field(default_factory=dict)


class LessonPlan(BaseModel):
    schema_version: str = SCHEMA_VERSION
    id: Identifier
    lesson_id: ModelOptionalIdentifier = None
    title: NonEmptyText
    source: str
    profile: ClassroomProfile
    objectives: list[str]
    activities: list[Activity]
    worksheet: list[str]
    answer: str
    buffer_min: int = Field(default=0, ge=0)
    shared_core_task: str | None = None
    pivot_rules: list[str] = Field(default_factory=list)
    exit_ticket: list[BloomAssessmentItem] = Field(default_factory=list)
    source_chunk_ids: list[Identifier] = Field(default_factory=list)
    review_status: ReviewStatus = "DRAFT"
    warnings: list[str] = Field(default_factory=list)
    version: int = Field(default=0, ge=0)
    parent_id: str | None = None


# ---------------------------------------------------------------------------
# 4. Issues, Critic Review, Surgical Patch, Routing, Q&A & Workflow State
# ---------------------------------------------------------------------------


class Issue(BaseModel):
    severity: Severity
    source: IssueSource = "validator"
    code: Identifier
    activity_id: str | None = None
    field_path: str | None = None
    evidence: NonEmptyText
    suggestion: NonEmptyText


class ActivityDirections(BaseModel):
    activity_id: NonEmptyText
    teacher_action: str = ""
    student_action: str = ""
    shared_core: str = ""


class TeachingDetails(BaseModel):
    """How to run a finished lesson in class. It cannot carry questions or answers."""

    activities: list[ActivityDirections] = Field(default_factory=list)
    practice_shared_core: str = ""
    support_hints: list[str] = Field(default_factory=list)
    pivot_rules: list[str] = Field(default_factory=list)


class SolvedQuestion(BaseModel):
    """One question solved without seeing the plan's answer."""

    id: NonEmptyText
    result: NonEmptyText
    choice: str = ""

    @field_validator("choice", mode="before")
    @classmethod
    def _blank_choice(cls, value: Any) -> Any:
        return "" if value is None else value


class IndependentSolutions(BaseModel):
    solutions: list[SolvedQuestion] = Field(default_factory=list)


class AnswerVerdict(BaseModel):
    """Whether one stored answer survived being solved again. A question without a verdict is unchecked."""

    id: NonEmptyText
    result: str = ""
    correct: bool


class AnswerComparison(BaseModel):
    answer_checks: list[AnswerVerdict] = Field(default_factory=list)


class ReviewResult(BaseModel):
    answer_checks: list[AnswerVerdict] = Field(default_factory=list)
    passed: bool
    blocking_count: int = Field(default=0, ge=0)
    quality_score: float = Field(default=0.0, ge=0.0, le=100.0)
    perspective_notes: dict[PerspectiveName, str] = Field(default_factory=dict)
    issues: list[Issue] = Field(default_factory=list)


class ActivityPatch(BaseModel):
    """Patch targeting one activity; backwards-compatible with demo UI PATCH payloads."""

    model_config = ConfigDict(extra="forbid")

    activity_id: ModelOptionalIdentifier = None
    description: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=900)
    ] | None = None
    minutes: int | None = Field(default=None, gt=0)
    objective_ids: list[Identifier] | None = None
    source_chunk_ids: list[Identifier] | None = None
    teacher_action: str | None = None
    student_action: str | None = None
    expected_product: str | None = None
    shared_core: str | None = None
    tiers: list[TierTask] | None = None

    @model_validator(mode="after")
    def require_at_least_one_update(self) -> ActivityPatch:
        mutable_fields = (
            self.description,
            self.minutes,
            self.objective_ids,
            self.source_chunk_ids,
            self.teacher_action,
            self.student_action,
            self.expected_product,
            self.shared_core,
            self.tiers,
        )
        if all(value is None for value in mutable_fields):
            raise ValueError("ActivityPatch must specify at least one field to update.")
        return self


class PlanPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    patches: list[ActivityPatch] = Field(default_factory=list)
    # Complete replacement for the exit-ticket questions with the same IDs; the other questions stay as they are.
    exit_ticket: list[BloomAssessmentItem] | None = None
    # The plan-level answer summary, which repeats results and must follow a corrected answer.
    answer: str | None = None
    pivot_rules: list[str] | None = None
    requires_replan: bool = False
    reason: str = ""


class TierPatchReply(BaseModel):
    """One tier in a model's repair: only the fields it changes, everything else stays as it was."""

    tier: TierName
    bloom_level: BloomLevel | None = None
    task: NonEmptyText | None = None
    hints: list[str] | None = None
    expected_product: str | None = None
    answer: NonEmptyText | None = None
    source_chunk_ids: list[Identifier] | None = None
    verification: MathVerificationSpec | None = None

    @field_validator("bloom_level", mode="before")
    @classmethod
    def _normalize_bloom(cls, value: Any) -> Any:
        return normalize_bloom_level(value)


class ActivityPatchReply(BaseModel):
    activity_id: ModelOptionalIdentifier = None
    description: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=900)
    ] | None = None
    minutes: int | None = Field(default=None, gt=0)
    objective_ids: list[Identifier] | None = None
    source_chunk_ids: list[Identifier] | None = None
    teacher_action: str | None = None
    student_action: str | None = None
    expected_product: str | None = None
    shared_core: str | None = None
    tiers: list[TierPatchReply] | None = None


class ExitTicketPatchReply(BaseModel):
    """One exit-ticket question in a model's repair: only the fields it changes."""

    id: NonEmptyText
    question: NonEmptyText | None = None
    options: list[NonEmptyText] | None = None
    answer: NonEmptyText | None = None
    misconception_target: str | None = None


class PlanPatchReply(BaseModel):
    """What the model returns for a repair. The Designer turns it into a complete, checked ``PlanPatch``."""

    patches: list[ActivityPatchReply] = Field(default_factory=list)
    exit_ticket: list[ExitTicketPatchReply] | None = None
    answer: str | None = None
    pivot_rules: list[str] | None = None
    requires_replan: bool = False
    reason: str = ""


class Question(BaseModel):
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
    lesson_id: Identifier | None = None


class RoutingRequest(BaseModel):
    mode: Literal["qa", "create", "edit", "free"] = "free"
    text: Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)] = ""
    plan_id: Identifier | None = None
    activity_id: Identifier | None = None
    lesson_id: Identifier | None = None
    objectives: list[
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=350)]
    ] | None = Field(default=None, max_length=20)
    profile: ClassroomProfile | None = None


class RouteDecision(BaseModel):
    action: Literal["qa", "create", "edit_activity", "replan", "clarify"]
    activity_id: str | None = None
    message: str | None = None


class ChatCitation(BaseModel):
    chunk_id: Identifier
    lesson_id: Identifier
    printed_page: int | None = Field(default=None, ge=1)
    quote: str = ""


class ChatAnswer(BaseModel):
    answer: NonEmptyText
    abstained: bool = False
    citations: list[ChatCitation] = Field(default_factory=list)
    scoped_lesson_id: ModelOptionalIdentifier = None


class TokenUsage(BaseModel):
    prompt_tokens: int = Field(default=0, ge=0)
    completion_tokens: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)


class RunMetadata(BaseModel):
    run_id: Identifier
    schema_version: str = SCHEMA_VERSION
    model: str = ""
    prompt_version: str = ""
    dataset_hash: str = ""
    latency_ms: int = Field(default=0, ge=0)
    retries: int = Field(default=0, ge=0)
    token_usage: TokenUsage = Field(default_factory=TokenUsage)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class VersionSnapshot(BaseModel):
    version: int = Field(ge=0)
    plan: LessonPlan
    hard_issues: list[Issue] = Field(default_factory=list)
    math_results: list[MathVerificationResult] = Field(default_factory=list)
    review: ReviewResult | None = None
    patched_activity_ids: list[Identifier] = Field(default_factory=list)
    diff_summary: list[str] = Field(default_factory=list)


class GraphState(BaseModel):
    schema_version: str = SCHEMA_VERSION
    request: RoutingRequest
    profile: ClassroomProfile
    retrieved_context_ids: list[Identifier] = Field(default_factory=list)
    context: RetrievedContext | None = None
    spec: CurriculumSpec | None = None
    plan: LessonPlan | None = None
    hard_issues: list[Issue] = Field(default_factory=list)
    math_results: list[MathVerificationResult] = Field(default_factory=list)
    review: ReviewResult | None = None
    history: list[VersionSnapshot] = Field(default_factory=list)
    attempt: int = Field(default=0, ge=0, le=3)
    status: GraphStatus = "PENDING"
    token_usage: TokenUsage = Field(default_factory=TokenUsage)
    metadata: RunMetadata | None = None
