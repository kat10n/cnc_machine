"""Выбор рабочего места для операции по A05 и прогнозу на момент запуска."""
from datetime import datetime
from typing import Literal, NamedTuple

from ..catalogs import read_table
from ..contracts import Issue, RouteInput, SourceRef, StationCandidate
from ..runtime import RunFiles
from ._forecast_data import CADENCE, latest_reading, read_readings
from ._operation_checks import _capacity_issue, _ids, _position_issue, _role


_STOP_REASONS = {"FAILURE": "действующий отказ", "PLANNED_MAINT": "плановое ТО"}


def active_machine_stops(files: RunFiles, as_of: datetime) -> dict[str, Issue]:
    """Интервалы остановки A09 и текущее ТО по последнему замеру станка."""
    events = read_table(files, "A09", "event_id", "machine_id started_at ended_at event_type")
    stops = {}
    maintenance_ends: dict[str, datetime] = {}
    for event_id, event in events.items():
        reason = _STOP_REASONS.get(event["event_type"])
        if reason is None:
            continue
        station = event["machine_id"]
        try:
            start = datetime.fromisoformat(event["started_at"])
            if start.utcoffset() is None:
                raise ValueError
            if start > as_of:
                continue
            if event["ended_at"]:
                end = datetime.fromisoformat(event["ended_at"])
                if end.utcoffset() is None or end <= start:
                    raise ValueError
                if end <= as_of:
                    if event["event_type"] == "PLANNED_MAINT":
                        maintenance_ends[station] = max(end, maintenance_ends.get(station, end))
                    continue
        except ValueError as exc:
            raise ValueError(f"A09/{event_id}: проверьте границы интервала и часовой пояс.") from exc
        issue = Issue(code="MACHINE_UNAVAILABLE", message=f"{reason} по A09/{event_id}",
                      source=SourceRef(file_id="A09", locator=event_id))
        stops.setdefault(station, issue)

    history = read_readings(files.read("A08"), "A08", as_of)
    updates = (read_readings(files.read("A10_01"), "A10_01", as_of)
               if "A10_01" in files.manifest.files else {})
    for station, rows in history.items():
        reading, source = latest_reading(rows, updates.get(station, []), "A08", "A10_01")
        if station in stops or reading is None or reading.state != "PLANNED_MAINT":
            continue
        if as_of - reading.time > CADENCE or maintenance_ends.get(station, reading.time) > reading.time:
            continue
        stamp = reading.time.isoformat()
        stops[station] = Issue(code="MACHINE_UNAVAILABLE", message=f"плановое ТО по {source}, {stamp}",
                               source=SourceRef(file_id=source, locator=f"{station}, {stamp}"))
    return stops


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
        issue = _position_issue(request, assignment, machine, role)
    return issue


def _score(value: float) -> str:
    return format(value, ".6g").replace(".", ",")


def choose_station(request: RouteInput, operation: dict, machines: dict, feature_ids: tuple[str, ...],
                   *, excluded: dict[str, Issue | None] | set[str], previous_station: str | None = None,
                   active_stops: dict[str, Issue] | None = None,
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
            issue = excluded.get(station) if isinstance(excluded, dict) else None
            if issue is None:
                reject(station, "REVIEW_REJECTED", "исключён по замечанию к назначению", station_ref)
            else:
                reject(station, issue.code, issue.message.rstrip("."), issue.source)
                refs.append(issue.source)
            continue
        if active_stops and station in active_stops:
            stop = active_stops[station]
            reject(station, stop.code, stop.message, stop.source)
            refs.append(stop.source)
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
