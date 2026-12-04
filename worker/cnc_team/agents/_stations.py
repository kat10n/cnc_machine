"""Выбор рабочего места для операции по A05 и прогнозу на момент запуска."""
from typing import Literal, NamedTuple

from ..contracts import Issue, RouteInput, SourceRef, StationCandidate
from ._operation_checks import _capacity_issue, _ids, _position_issue, _role


class StationProblem(Exception):
    def __init__(self, status: Literal["blocked", "needs_engineer"], issue: Issue):
        super().__init__(issue.message)
        self.status = status
        self.issue = issue


class _Assignment(NamedTuple):
    # Используем те же проверки хода и точности, которыми агент 4 проверяет назначение.
    workstation_id: str
    feature_ids: tuple[str, ...]
    number: None = None


def _technical_issue(request, machine, station, code, role, feature_ids):
    ref = SourceRef(file_id=request.equipment_file, locator=station)
    if machine is None:
        return Issue(code="CATALOG_DATA", message="отсутствует строка A05_01", source=ref)
    availability = machine["available"].casefold()
    if availability not in {"yes", "no"}:
        return Issue(code="CATALOG_DATA", message="требуется уточнить доступность", source=ref)
    if availability == "no":
        return Issue(code="MACHINE_UNAVAILABLE", message="недоступен по A05", source=ref)
    if code not in _ids(machine["operation_ids"]):
        return Issue(code="OPERATION_UNSUPPORTED", message="операция отсутствует в перечне рабочего места", source=ref)
    assignment = _Assignment(station, feature_ids)
    issue = _capacity_issue(request, assignment, machine, role)
    if issue is None and role in {"pocket", "ledge", "counterbore", "drill", "predrill", "ream"}:
        issue = _position_issue(request, assignment, machine)
    return issue


def _score(value: float) -> str:
    return format(value, ".6g").replace(".", ",")


def choose_station(request: RouteInput, operation: dict, machines: dict, feature_ids: tuple[str, ...],
                   *, excluded: set[str], previous_station: str | None = None,
                   decisions: list[StationCandidate] | None = None
                   ) -> tuple[str, str, tuple[SourceRef, ...]]:
    code = operation["operation_id"]
    role = _role(operation)
    uses_forecast = role not in {"inspect", "transfer"}
    operation_ref = SourceRef(file_id=request.operations_file, locator=code)
    refs = [operation_ref]
    rule = next((r for r in request.rules.rules if r.rule_id == "U03"), None)
    if rule is not None:
        refs.append(rule.source)
    risks = {risk.machine_id: risk for risk in request.forecast.risks}
    limit = request.forecast.alert_threshold
    candidates = sorted(set(_ids(operation["machine_ids"])))
    ranked = []
    reasons = []
    needs_attention = []
    forecast_stations = []

    def reject(station, code, message, source, risk=None, *, include_in_rationale=True):
        if include_in_rationale:
            reasons.append(f"{station}: {message}")
        if decisions is not None:
            decisions.append(StationCandidate(workstation_id=station, status="rejected",
                                              code=code, message=message, source=source, risk=risk))

    if uses_forecast and decisions is not None:
        for station in sorted(risks.keys() - set(candidates)):
            reject(station, "OPERATION_UNSUPPORTED", "Станок не указан для этой операции в A05.",
                   operation_ref, include_in_rationale=False)
    for station in candidates:
        station_ref = SourceRef(file_id=request.equipment_file, locator=station)
        forecast_ref = SourceRef(file_id="forecast-01-out", locator=f"risks/{station}")
        refs.append(station_ref)
        if station in request.unavailable_machine_ids:
            source = request.unavailability_sources.get(station, station_ref)
            reject(station, "SHOP_UNAVAILABLE", "исключён изменением условий цеха", source)
            if source != station_ref:
                refs.append(source)
            continue
        if station in excluded:
            reject(station, "REVIEW_REJECTED", "исключён по замечанию к назначению", station_ref)
            continue
        issue = _technical_issue(request, machines.get(station), station, code, role, feature_ids)
        if issue:
            reject(station, issue.code, issue.message, issue.source)
            if issue.code == "CATALOG_DATA":
                needs_attention.append(issue.source)
            continue
        if not uses_forecast:
            ranked.append((0.0, station))
            continue

        forecast_stations.append(station)
        risk = risks.get(station)
        if risk is None or risk.status == "insufficient_data":
            reject(station, "RISK_UNAVAILABLE", risk.reason if risk is not None else "нет оценки риска",
                   forecast_ref)
            needs_attention.append(SourceRef(file_id="A08", locator=station))
        elif risk.status == "active_failure":
            reject(station, "ACTIVE_FAILURE", "действующий отказ", forecast_ref)
        elif limit is None:
            reject(station, "RISK_THRESHOLD_MISSING", f"для индекса {_score(risk.probability)} не задан порог",
                   forecast_ref, risk.probability)
            needs_attention.append(SourceRef(file_id="forecast-01-out", locator="alert_threshold"))
        elif risk.probability >= limit:
            reject(station, "RISK_TOO_HIGH", f"индекс {_score(risk.probability)} достиг порога {_score(limit)}",
                   forecast_ref, risk.probability)
            needs_attention.append(SourceRef(file_id="forecast-01-out", locator=f"risks/{station}"))
        else:
            ranked.append((risk.probability, station))

    if forecast_stations:
        stations = ", ".join(forecast_stations)
        refs.extend((
            SourceRef(file_id="A08", locator=f"{stations}, срез {request.context.as_of.isoformat()}"),
            SourceRef(file_id="A09", locator=f"Интервалы событий для {stations}"),
            SourceRef(file_id="forecast-01-out", locator=f"{request.forecast.model_version}, {stations}"),
        ))
    if not ranked:
        details = ". ".join(reasons) or "В справочнике нет рабочих мест для этой операции"
        if needs_attention:
            raise StationProblem("needs_engineer", Issue(
                code="STATION_REQUIRES_ENGINEER", message=f"{code}. {details}. Требуется решение технолога.",
                source=needs_attention[0]))
        raise StationProblem("blocked", Issue(
            code="NO_FEASIBLE_STATION", message=f"{code}. {details}. Нет доступного применимого рабочего места.",
            source=operation_ref))

    _, selected = min(ranked, key=lambda item: (item[0], item[1] != previous_station, item[1]))
    if decisions is not None:
        for value, station in ranked:
            accepted = station == selected
            decisions.append(StationCandidate(
                workstation_id=station, status="selected" if accepted else "alternative",
                code="SELECTED" if accepted else "FEASIBLE_ALTERNATIVE",
                message="Рабочее место выбрано." if accepted else "Допустимый вариант.",
                source=operation_ref, risk=value if uses_forecast else None))
    rationale = f"Для {code} выбрано рабочее место {selected} по справочникам A05."
    if uses_forecast:
        scores = ", ".join(f"{station} — {_score(value)}" for value, station in ranked)
        rationale += (f" Среди пригодных станков выбран минимальный индекс риска на {request.forecast.horizon_hours} ч. "
                      f"Индексы при пороге {_score(limit)}: {scores}.")
    if reasons:
        rationale += " " + ". ".join(reasons) + "."
    return selected, rationale, tuple(refs)
