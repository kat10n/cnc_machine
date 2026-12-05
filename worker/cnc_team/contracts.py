"""Versioned data exchanged by the six agents. File IDs refer to an input manifest."""
from __future__ import annotations

from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import (
    AwareDatetime, BaseModel, ConfigDict, Field,
    PositiveFloat, PositiveInt, StringConstraints, model_validator,
)

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
SizeMM = tuple[PositiveFloat, PositiveFloat, PositiveFloat]
Probability = Annotated[float, Field(ge=0, le=1)]
MachineID = Literal["M01", "M02", "M03"]
SCHEMA_VERSION = "1.0"


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


class RunContext(Record):
    purpose: Literal["case", "fixture"] = "case"
    run_id: UUID
    part_id: Text
    revision: Text
    as_of: AwareDatetime
    dataset_version: str = Field(pattern=r"^[0-9a-f]{64}$")
    parent_run_id: UUID | None = None

    @model_validator(mode="after")
    def check_parent(self) -> Self:
        if self.parent_run_id == self.run_id:
            raise ValueError("A run cannot be its own parent")
        return self


class Message(Record):
    context: RunContext

    @model_validator(mode="after")
    def check_handoffs(self) -> Self:
        for name in type(self).model_fields:
            value = getattr(self, name)
            if isinstance(value, Message) and value.context != self.context:
                raise ValueError(f"{name} belongs to a different run or input revision")
        return self


class SourceRef(Record):
    """File ID and an address inside it, e.g. A02 / RQ-25 or A04 / U03."""
    file_id: Text
    locator: Text


Sources = Annotated[tuple[SourceRef, ...], Field(min_length=1)]


class Job(Record):
    material: Text
    stock_mm: SizeMM
    lot_size: PositiveInt
    source: SourceRef


class StationCandidate(Record):
    workstation_id: Text
    status: Literal["selected", "alternative", "rejected"]
    code: Text
    message: Text
    source: SourceRef
    risk: Probability | None = None


class Issue(Record):
    code: Text
    message: Text
    source: SourceRef
    operation_number: Text | None = None
    op_uid: Text | None = None
    candidates: tuple[StationCandidate, ...] = ()


RuleQuestionMethod = Literal["search", "local", "alice"]


class RulesInput(Message):
    job: Job
    rules_file: Text
    forms_file: Text
    include_sketch: bool = False
    technologist_question: Text | None = None
    question_method: RuleQuestionMethod = "search"


class Rule(Record):
    rule_id: Text
    quote: Text
    applies_to: Text
    source: SourceRef


class RuleQuestionAnswer(Record):
    question: Text
    method: RuleQuestionMethod
    model_id: Text
    status: Literal["answered", "no_answer", "unavailable", "invalid_response"]
    matches: tuple[Rule, ...] = ()
    note: Text | None = None

    @model_validator(mode="after")
    def check_status(self) -> Self:
        if (self.status == "answered") != bool(self.matches):
            raise ValueError("Only an answered question may contain selected clauses")
        if len({r.rule_id for r in self.matches}) != len(self.matches):
            raise ValueError("A source clause can only appear once per answer")
        if self.status in {"unavailable", "invalid_response"} and not self.note:
            raise ValueError("An unsuccessful lookup needs an explanation")
        return self


class RulesOutput(Message):
    extractor_version: Text | None = None
    rules: tuple[Rule, ...]
    questions: tuple[Text, ...] = ()
    pending_rules: tuple[Rule, ...] = ()
    issues: tuple[Issue, ...] = ()
    reference_only_rules: tuple[Rule, ...] = ()
    question_answer: RuleQuestionAnswer | None = None

    @model_validator(mode="before")
    @classmethod
    def read_previous_snapshot(cls, value):
        # Previous runs may carry optional annotations alongside the full source clauses.
        if isinstance(value, dict) and "model_assistance" in value:
            return {key: item for key, item in value.items() if key != "model_assistance"}
        return value

    @property
    def requires_engineering_review(self) -> bool:
        return bool(self.issues)

    @model_validator(mode="after")
    def check_rules(self) -> Self:
        entries = (*self.rules, *self.reference_only_rules, *self.pending_rules)
        by_id = {rule.rule_id: rule for rule in entries}
        if len(by_id) != len(entries):
            raise ValueError("Duplicate rule_id")
        if not self.rules and not self.questions:
            raise ValueError("An empty rule set needs an explanation in questions")
        if self.pending_rules and not self.issues:
            raise ValueError("Unreviewed clauses need an issue for the engineer")
        if self.question_answer:
            verified = {r.rule_id: r for r in (*self.rules, *self.reference_only_rules)}
            for match in self.question_answer.matches:
                if verified.get(match.rule_id) != match:
                    raise ValueError("An answer must reproduce the full verified source clause")
        return self


class GeometryInput(Message):
    step_file: Text
    requirements_file: Text


class Feature(Record):
    feature_id: Text
    kind: Text
    side: Text
    source: SourceRef
    center_mm: tuple[float, float, float] | None = None
    axis: tuple[float, float, float] | None = None
    diameter_mm: PositiveFloat | None = None
    depth_mm: PositiveFloat | None = None
    through: bool | None = None
    dimensions_mm: tuple[Annotated[float, Field(ge=0)], ...] | None = None
    min_corner_radius_mm: Annotated[float, Field(ge=0)] | None = None


class Requirement(Record):
    """lower and upper are inclusive absolute acceptance limits in unit, never deviations."""
    requirement_id: Text
    feature_id: Text
    parameter: Text
    instrument_id: Text | None = None
    source: SourceRef
    nominal: float | str | None = None
    lower: float | None = None
    upper: float | None = None
    unit: Text | None = None
    datum_ids: tuple[Text, ...] = ()

    @model_validator(mode="after")
    def check_limits(self) -> Self:
        check_limits(self.lower, self.upper, self.unit)
        return self


def check_limits(lower: float | None, upper: float | None, unit: str | None) -> None:
    if (lower is not None or upper is not None) and unit is None:
        raise ValueError("Numerical limits require a unit")
    if lower is not None and upper is not None and lower > upper:
        raise ValueError("Lower limit exceeds upper limit")


class GeometryOutput(Message):
    bounds_mm: SizeMM = Field(description="Overall X, Y, Z dimensions from STEP, in mm")
    features: tuple[Feature, ...]
    requirements: tuple[Requirement, ...]
    unmatched_requirement_ids: tuple[Text, ...] = ()
    questions: tuple[Text, ...] = ()
    requires_engineering_review: bool = False

    @model_validator(mode="after")
    def check_links(self) -> Self:
        features = {row.feature_id for row in self.features}
        requirements = {row.requirement_id for row in self.requirements}
        if len(features) != len(self.features) or len(requirements) != len(self.requirements):
            raise ValueError("Duplicate feature or requirement ID")
        if self.requires_engineering_review and not self.questions:
            raise ValueError("A geometry review needs a question for the engineer")
        unmatched = set(self.unmatched_requirement_ids)
        if unmatched - requirements or (unmatched and not self.questions):
            raise ValueError("Unmatched requirements need a known requirement ID and a question")
        for row in self.requirements:
            if row.feature_id not in features and row.requirement_id not in unmatched:
                raise ValueError(f"{row.requirement_id}: unknown feature {row.feature_id}")
        return self


class ForecastInput(Message):
    history_file: Text
    events_file: Text
    observations_file: Text | None = None


class MachineRisk(Record):
    machine_id: MachineID
    probability: Probability | None
    status: Literal["estimated", "active_failure", "insufficient_data"] = "estimated"
    reason: Text | None = None

    @model_validator(mode="after")
    def check_risk(self) -> Self:
        if self.status == "estimated" and self.probability is None:
            raise ValueError("An estimated risk needs a probability")
        if self.status != "estimated" and (self.probability is not None or not self.reason):
            raise ValueError("An unavailable risk needs a reason and null probability")
        return self


class ForecastMetrics(Record):
    metric: Text
    value: float
    training_rows: PositiveInt
    validation_rows: PositiveInt
    validation_start: AwareDatetime
    validation_end: AwareDatetime


class ForecastOutput(Message):
    model_version: Text
    horizon_hours: Literal[24] = 24
    risks: tuple[MachineRisk, ...]
    feature_names: tuple[Text, ...] = ()
    alert_threshold: Probability | None = None
    data_notes: tuple[Text, ...] = ()
    metrics: ForecastMetrics | None = None

    @model_validator(mode="after")
    def check_forecasts(self) -> Self:
        ids = {row.machine_id for row in self.risks}
        if len(self.risks) != 3 or ids != {"M01", "M02", "M03"}:
            raise ValueError("Expected exactly one risk for each of M01, M02 and M03")
        if self.metrics and not (
            self.metrics.validation_start <= self.metrics.validation_end <= self.context.as_of
        ):
            raise ValueError("Invalid validation period for this forecast")
        return self


class Operation(Record):
    """number is the MK position (e.g. '030'); operation_code is the A05 ID."""
    number: Text
    operation_code: Text
    workstation_id: Text
    feature_ids: tuple[Text, ...]
    setup: Text
    rationale: Text
    sources: Sources
    depends_on: tuple[Text, ...] = ()
    setup_min_per_batch: Annotated[float, Field(ge=0)] | None = None
    piece_min: Annotated[float, Field(ge=0)] | None = None
    op_uid: Text | None = None
    candidates: tuple[StationCandidate, ...] = ()


class RejectedAssignment(Record):
    operation_code: Text
    feature_ids: tuple[Text, ...]
    workstation_id: Text
    reason: Issue | None = None


class RouteInput(Message):
    job: Job
    rules: RulesOutput
    geometry: GeometryOutput
    forecast: ForecastOutput
    equipment_file: Text
    operations_file: Text
    transitions_file: Text = "A05_03"
    resources_file: Text = "A06_01"
    rejected_assignments: tuple[RejectedAssignment, ...] = ()
    unavailable_machine_ids: tuple[Text, ...] = ()
    unavailability_sources: dict[Text, SourceRef] = Field(default_factory=dict)
    previous_operations: tuple[Operation, ...] = ()
    feedback: tuple[Issue, ...] = ()

    @model_validator(mode="after")
    def check_feedback(self) -> Self:
        if bool(self.previous_operations) != bool(self.feedback):
            raise ValueError("A revision needs both previous operations and review feedback")
        previous = {op.number for op in self.previous_operations}
        for item in self.feedback:
            if item.operation_number is not None and item.operation_number not in previous:
                raise ValueError(f"Feedback refers to unknown operation {item.operation_number}")
        return self


class RouteOutput(Message):
    status: Literal["proposed", "blocked", "needs_engineer"] = "proposed"
    operations: tuple[Operation, ...]
    issues: tuple[Issue, ...] = ()

    @model_validator(mode="after")
    def check_sequence(self) -> Self:
        if self.status == "proposed" and (not self.operations or self.issues):
            raise ValueError("A proposed route needs operations and no blocking issues")
        if self.status != "proposed" and not self.issues:
            raise ValueError("A blocked route or request for an engineer needs an issue")
        seen: set[str] = set()
        uids: set[str] = set()
        for op in self.operations:
            if op.number in seen or not set(op.depends_on) <= seen:
                raise ValueError(f"{op.number}: duplicate number or invalid predecessor")
            seen.add(op.number)
            if op.op_uid is not None:
                if op.op_uid in uids:
                    raise ValueError(f"{op.number}: duplicate op_uid")
                uids.add(op.op_uid)
        return self


RequirementScope = Literal["whole_part", "fixture_fragment"]


class ReviewInput(Message):
    requirement_scope: RequirementScope = "whole_part"
    job: Job
    rules: RulesOutput
    geometry: GeometryOutput
    route: RouteOutput
    equipment_file: Text
    operations_file: Text
    transitions_file: Text
    resources_file: Text
    cutting_file: Text

    @model_validator(mode="after")
    def check_route_features(self) -> Self:
        if self.requirement_scope == "fixture_fragment" and self.context.purpose != "fixture":
            raise ValueError("Частичная проверка допустима только для учебного фрагмента маршрута.")
        known = {row.feature_id for row in self.geometry.features}
        for op in self.route.operations:
            if not set(op.feature_ids) <= known:
                raise ValueError(f"{op.number} refers to an unknown feature")
        return self


class Transition(Record):
    operation_number: Text
    transition_code: Text
    description: Text
    setup: Text
    sources: Sources
    tool_id: Text | None = None
    fixture_id: Text | None = None
    holder_id: Text | None = None
    mode_id: Text | None = None
    spindle_rpm: PositiveFloat | None = None
    feed_mm_min: PositiveFloat | None = None
    depth_mm: PositiveFloat | None = None


class Inspection(Record):
    operation_number: Text
    requirement_id: Text
    instrument_id: Text
    method: Text
    sources: Sources
    lower: float | None = None
    upper: float | None = None
    unit: Text | None = None
    conclusion: Literal["Подлежит измерению"] = "Подлежит измерению"

    @model_validator(mode="after")
    def check_limits(self) -> Self:
        check_limits(self.lower, self.upper, self.unit)
        return self


class ReviewOutput(Message):
    status: Literal["approved", "revise", "blocked", "needs_engineer"]
    transitions: tuple[Transition, ...] = ()
    checks: tuple[Inspection, ...] = ()
    issues: tuple[Issue, ...] = ()

    @model_validator(mode="after")
    def check_verdict(self) -> Self:
        if self.status == "approved":
            if self.issues or not self.transitions or not self.checks:
                raise ValueError("Approval requires transitions, inspections and no open issues")
        elif not self.issues:
            raise ValueError("A non-approved review must explain the issue")
        return self


class ExportInput(Message):
    job: Job
    rules: RulesOutput
    geometry: GeometryOutput
    forecast: ForecastOutput
    route: RouteOutput
    review: ReviewOutput
    forms_file: Text
    forecast_form_file: Text

    @model_validator(mode="after")
    def check_links(self) -> Self:
        if self.rules.requires_engineering_review:
            raise ValueError("Для выпуска комплекта сначала разрешите вопросы по применимости правил.")
        if self.review.status != "approved" or self.route.status != "proposed":
            raise ValueError("Only an approved route can be exported as a complete package")
        numbers = {row.number for row in self.route.operations}
        covered = {row.operation_number for row in (*self.review.transitions, *self.review.checks)}
        if numbers != covered:
            raise ValueError("Export requires verified transitions or inspections for every operation")
        requirements = {row.requirement_id: row for row in self.geometry.requirements}
        if self.geometry.requires_engineering_review:
            raise ValueError("Нужна сверка геометрии: " + " ".join(self.geometry.questions))
        if self.geometry.unmatched_requirement_ids:
            raise ValueError("Unmatched geometry requirements prevent export as a complete package")
        if requirements.keys() - {row.requirement_id for row in self.review.checks}:
            raise ValueError("Inspection plan is missing A02 requirements")
        for check in self.review.checks:
            requirement = requirements.get(check.requirement_id)
            if requirement is None:
                raise ValueError(f"Inspection refers to unknown requirement {check.requirement_id}")
            if requirement.instrument_id and requirement.instrument_id != check.instrument_id:
                raise ValueError(f"{check.requirement_id}: inspection instrument differs from A02")
            if (requirement.lower, requirement.upper) != (check.lower, check.upper):
                raise ValueError(f"{check.requirement_id}: inspection limits differ from A02")
            if requirement.unit != check.unit:
                raise ValueError(f"{check.requirement_id}: inspection unit differs from A02")
        return self


DocumentKind = Literal[
    "route_card", "operation_card", "inspection_card", "input_summary",
    "risk_summary", "questions", "sketch", "vibration_summary",
]


class DocumentRef(Record):
    kind: DocumentKind
    artifact_id: Text
    operation_numbers: tuple[Text, ...] = ()
    section: Text | None = None


class ExportOutput(Message):
    documents: tuple[DocumentRef, ...]
    sketch_issues: tuple[Issue, ...] = ()

    @model_validator(mode="after")
    def check_package(self) -> Self:
        if len({d.artifact_id for d in self.documents}) != len(self.documents):
            raise ValueError("В описи повторяется имя выходного файла.")
        required = {"route_card", "operation_card", "inspection_card", "input_summary",
                    "risk_summary", "questions"}
        if missing := required - {doc.kind for doc in self.documents}:
            raise ValueError(f"Missing required document kinds: {sorted(missing)}")
        return self
