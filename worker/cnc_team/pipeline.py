"""Оркестрация шести ролей; бизнес-логика передаётся явными зависимостями."""
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Literal, TypeVar

from . import contracts as c
from .routing_feedback import remember_rejections


@dataclass(frozen=True)
class Agents:
    rules: Callable[[c.RulesInput], c.RulesOutput]
    geometry: Callable[[c.GeometryInput], c.GeometryOutput]
    forecast: Callable[[c.ForecastInput], c.ForecastOutput]
    route: Callable[[c.RouteInput], c.RouteOutput]
    review: Callable[[c.ReviewInput], c.ReviewOutput]
    export: Callable[[c.ExportInput], c.ExportOutput]


@dataclass(frozen=True)
class PipelineResult:
    status: Literal["completed", "blocked", "needs_engineer"]
    attempts: int
    reason: str
    issues: tuple[c.Issue, ...] = ()
    export: c.ExportOutput | None = None


Observer = Callable[[str, int, c.Message, c.Message], None]
Response = TypeVar("Response", bound=c.Message)


def validate_response(request: c.Message, response: Response, expected: type[Response]) -> None:
    if not isinstance(response, expected):
        raise TypeError(f"Ожидался ответ {expected.__name__}.")
    if response.context != request.context:
        raise ValueError("Ответ относится к другому запуску или версии.")
    if isinstance(request, c.ReviewInput) and isinstance(response, c.ReviewOutput):
        operations = {op.number for op in request.route.operations}
        for entry in (*response.issues, *response.transitions, *response.checks):
            if entry.operation_number is not None and entry.operation_number not in operations:
                raise ValueError(f"Проверка ссылается на неизвестную операцию {entry.operation_number}.")
    if isinstance(request, c.ExportInput) and isinstance(response, c.ExportOutput):
        numbers = {op.number for op in request.route.operations}
        machining = {op.number for op in request.route.operations if op.workstation_id not in {"Q01", "LOG01"}}
        coverage: dict[str, set[str]] = {}
        for doc in response.documents:
            refs = set(doc.operation_numbers)
            if refs - numbers:
                raise ValueError(f"{doc.artifact_id}: ссылка на операцию вне согласованной МК.")
            if doc.kind in ("operation_card", "inspection_card", "sketch") and not refs:
                raise ValueError(f"{doc.artifact_id}: у карты должен быть номер операции.")
            if doc.kind == "sketch" and (len(doc.operation_numbers) != 1 or not refs <= machining
                                         or refs & coverage.get("sketch", set())
                                         or not doc.artifact_id.endswith(".pdf")):
                raise ValueError(f"{doc.artifact_id}: ожидается одна PDF-карта для операции обработки.")
            coverage.setdefault(doc.kind, set()).update(refs)
        # Q01 — отдельная ОК контроля, LOG01 — строка перемещения в МК.
        for op in request.route.operations:
            if op.workstation_id == "LOG01":
                continue
            kind = "inspection_card" if op.workstation_id == "Q01" else "operation_card"
            if op.number not in coverage.get(kind, set()):
                raise ValueError(f"У операции {op.number} отсутствует связанная ОК.")


def make_export_input(inspect: c.ReviewInput, review: c.ReviewOutput, forecast: c.ForecastOutput,
                      *, forms_file: str = "A07_01") -> c.ExportInput:
    """Один и тот же стык 4 → 5 для автономного запуска и полного оркестратора."""
    return c.ExportInput(context=inspect.context, job=inspect.job, rules=inspect.rules,
                         geometry=inspect.geometry, forecast=forecast, route=inspect.route,
                         review=review, forms_file=forms_file, forecast_form_file="A07_02")


def _receive(stage: str, attempt: int, request: c.Message, output: Response,
             expected: type[Response], observe: Observer | None) -> Response:
    validate_response(request, output, expected)
    if observe:
        observe(stage, attempt, request, output)
    return output


def run_pipeline(
    agents: Agents,
    rules_input: c.RulesInput,
    geometry_input: c.GeometryInput,
    forecast_input: c.ForecastInput,
    *,
    unavailable_machine_ids: tuple[str, ...] = (),
    unavailability_sources: dict[str, c.SourceRef] | None = None,
    max_attempts: int = 3,
    requirement_scope: c.RequirementScope = "whole_part",
    observe: Observer | None = None,
) -> PipelineResult:
    """Вызывает экспорт только после одобрения. observe получает пары сообщений по порядку."""
    context = rules_input.context
    if geometry_input.context != context or forecast_input.context != context:
        raise ValueError("Входы 1, 2 и 6 относятся к разным запускам или версиям.")
    if max_attempts < 1:
        raise ValueError("Для проверки маршрута нужна как минимум одна попытка.")

    with ThreadPoolExecutor(max_workers=3) as pool:
        rules_task = pool.submit(agents.rules, rules_input)
        geometry_task = pool.submit(agents.geometry, geometry_input)
        forecast_task = pool.submit(agents.forecast, forecast_input)
        rules = _receive("rules", 1, rules_input, rules_task.result(), c.RulesOutput, observe)
        geometry = _receive("geometry", 1, geometry_input, geometry_task.result(), c.GeometryOutput, observe)
        forecast = _receive("forecast", 1, forecast_input, forecast_task.result(), c.ForecastOutput, observe)

    plan = c.RouteInput(context=context, job=rules_input.job, rules=rules, geometry=geometry,
                        forecast=forecast, equipment_file="A05_01", operations_file="A05_02",
                        unavailable_machine_ids=unavailable_machine_ids,
                        unavailability_sources=unavailability_sources or {})
    return run_route_pipeline(agents, plan, max_attempts=max_attempts, requirement_scope=requirement_scope,
                              forms_file=rules_input.forms_file, observe=observe)


def run_route_pipeline(
    agents: Agents, plan: c.RouteInput, *, max_attempts: int = 3,
    requirement_scope: c.RequirementScope = "whole_part", forms_file: str = "A07_01",
    observe: Observer | None = None,
) -> PipelineResult:
    """Принимает результаты ролей 1, 2 и 6 и исполняет согласование 3 ⇄ 4 с выпуском карт."""
    if max_attempts < 1:
        raise ValueError("Для проверки маршрута нужна как минимум одна попытка.")
    for attempt in range(1, max_attempts + 1):
        route = _receive("route", attempt, plan, agents.route(plan), c.RouteOutput, observe)
        if route.status != "proposed":
            return PipelineResult(route.status, attempt, route.issues[0].message, route.issues)
        if plan.previous_operations and plan.previous_operations == route.operations:
            return PipelineResult("needs_engineer", attempt,
                                  "Планировщик повторил отклонённое назначение без изменений.", plan.feedback)
        if any(op.workstation_id in plan.unavailable_machine_ids for op in route.operations):
            raise ValueError("Маршрут содержит назначение на недоступное рабочее место.")

        inspect = c.ReviewInput(context=plan.context, job=plan.job, rules=plan.rules, geometry=plan.geometry,
                                requirement_scope=requirement_scope,
                                route=route, equipment_file=plan.equipment_file, operations_file=plan.operations_file,
                                transitions_file=plan.transitions_file, resources_file=plan.resources_file,
                                cutting_file="A06_02")
        review = _receive("review", attempt, inspect, agents.review(inspect), c.ReviewOutput, observe)
        if review.status == "approved":
            export_request = make_export_input(inspect, review, plan.forecast, forms_file=forms_file)
            package = _receive("export", 1, export_request, agents.export(export_request), c.ExportOutput, observe)
            return PipelineResult("completed", attempt, "Комплект прошёл проверку.", export=package)
        if review.status != "revise":
            return PipelineResult(review.status, attempt, review.issues[0].message, review.issues)
        plan = plan.model_copy(update={"previous_operations": route.operations, "feedback": review.issues,
                                       "rejected_assignments": remember_rejections(plan)})

    return PipelineResult("needs_engineer", max_attempts, "Исчерпаны попытки пересмотра.", plan.feedback)
