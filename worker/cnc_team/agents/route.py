"""Агент 3. Проектирование маршрута по геометрии детали и условиям учебного цеха."""
from collections import defaultdict, deque
from decimal import Decimal, InvalidOperation
import json
from uuid import NAMESPACE_OID, uuid5

from ..catalogs import read_table
from ..contracts import Issue, Operation, RouteInput, RouteOutput, SourceRef
from ..routing_feedback import STATION_ISSUES, remember_rejections
from ..runtime import RunFiles
from ._operation_checks import _role
from ._plan_steps import PlanProblem, PlanStep, plan_steps
from ._stations import StationProblem, active_machine_stops, choose_station
from .geometry import finished_size_issue


def _norm(row: dict, column: str) -> float | None:
    raw = row[column].replace(",", ".")
    if not raw:
        return None
    try:
        value = Decimal(raw)
        if not value.is_finite() or value < 0:
            raise ValueError
        return float(value)
    except (InvalidOperation, ValueError, OverflowError) as exc:
        raise ValueError(f"A05_02, {row['operation_id']}: некорректная норма {column} = {raw!r}.") from exc


def _numbers(steps, previous) -> list[str]:
    """Сохраняем номера совпавших операций. Вставки по возможности занимают промежутки."""
    default = [f"{i * 10:03d}" for i in range(1, len(steps) + 1)]
    if not previous:
        return default
    def keys(codes_and_elements):
        base = [(code, tuple(sorted(ids))) for code, ids in codes_and_elements]
        for i, key in enumerate(base):
            if key[1]:
                yield key
            else:
                # Одинаковые перемещения различаются соседними операциями МК.
                yield (key, base[i - 1] if i else None, base[i + 1] if i + 1 < len(base) else None)

    old = defaultdict(deque)
    for key, op in zip(keys((o.operation_code, o.feature_ids) for o in previous), previous, strict=True):
        old[key].append(op.number)
    anchors = [(-1, 0)]
    for pos, key in enumerate(keys((s.code, s.feature_ids) for s in steps)):
        candidates = old[key]
        if not candidates:
            continue
        number = candidates.popleft()
        if not number.isascii() or not number.isdecimal():
            return default
        anchors.append((pos, int(number)))
    pos, num = anchors[-1]
    anchors.append((len(steps), num + 10 * (len(steps) - pos)))
    numbers = []
    for (left, start), (right, stop) in zip(anchors, anchors[1:]):
        count = right - left
        if stop - start < count:
            return default
        for offset in range(1, count + 1):
            if left + offset < len(steps):
                value = start + (stop - start) * offset // count
                numbers.append(f"{value:03d}")
    return numbers


def _uids(part_id: str, steps: list[PlanStep]) -> list[str]:
    identities = [(step.code, sorted(step.feature_ids), step.setup) for step in steps]
    occurrences = defaultdict(int)
    result = []
    for i, identity in enumerate(identities):
        if not identity[1]:
            identity = (identity, identities[i - 1] if i else None,
                        identities[i + 1] if i + 1 < len(identities) else None)
        key = json.dumps(identity, ensure_ascii=False, separators=(",", ":"))
        occurrences[key] += 1
        result.append(str(uuid5(NAMESPACE_OID, f"{part_id}/{key}/{occurrences[key]}")))
    return result


def run(request: RouteInput, *, files: RunFiles) -> RouteOutput:
    """Построить предложение с основаниями назначений либо назвать препятствия."""
    if issue := finished_size_issue(files, request.geometry.bounds_mm):
        return RouteOutput(context=request.context, status="needs_engineer", operations=(), issues=(issue,))
    if request.rules.requires_engineering_review:
        return RouteOutput(context=request.context, status="needs_engineer", operations=(), issues=request.rules.issues)
    if not request.rules.rules:
        issue = Issue(code="MISSING_RULES", message="Для маршрута требуется подтверждённый перечень правил цеха.",
                      source=SourceRef(file_id="A04", locator="Правила цеха"))
        return RouteOutput(context=request.context, status="needs_engineer", operations=(), issues=(issue,))
    repairable = STATION_ISSUES | {"MISSING_PREDRILL", "MISSING_TRANSFER", "MISSING_TARGET", "MISSING_FINAL_CONTROL",
                                  "WRONG_ACCESS_SIDE", "MISSING_FEATURE_OPERATION", "MISSING_STOCK_REMOVAL",
                                  "MISSING_COUNTERBORE", "FEATURE_OPERATION_MISMATCH", "UNKNOWN_ASSIGNMENT"}
    unresolved = tuple(issue for issue in request.feedback if issue.code not in repairable)
    if unresolved:
        return RouteOutput(context=request.context, status="needs_engineer", operations=(), issues=unresolved)
    machines = read_table(files, request.equipment_file, "machine_id",
                          "available operation_ids capacity_x_mm capacity_y_mm capacity_z_mm positioning_limit_mm")
    operations = read_table(files, request.operations_file, "operation_id",
                            "operation_name method machine_ids transition_ids control measurement_ids note "
                            "setup_min_per_batch piece_min")
    transitions = read_table(files, request.transitions_file, "transition_id", "operation_id action tool_id")
    resources = read_table(files, request.resources_file, "resource_id", "category diameter_mm description")
    override_errors = sorted(set(request.unavailable_machine_ids) - machines.keys())
    if override_errors:
        issue = Issue(code="UNKNOWN_WORKSTATION", message="В изменении условий неизвестные места: " +
                      ", ".join(override_errors), source=SourceRef(file_id=request.equipment_file, locator="machine_id"))
        return RouteOutput(context=request.context, status="needs_engineer", operations=(), issues=(issue,))
    try:
        steps = plan_steps(request, operations, transitions, resources)
    except PlanProblem as exc:
        return RouteOutput(context=request.context, status=exc.status, operations=(), issues=(exc.issue,))

    active_stops = active_machine_stops(files, request.context.as_of)
    rejected = defaultdict(dict)
    for item in remember_rejections(request):
        rejected[item.operation_code, tuple(sorted(item.feature_ids))][item.workstation_id] = item.reason
    previous = {(op.operation_code, tuple(sorted(op.feature_ids))): op for op in request.previous_operations}
    problems = []
    statuses = set()

    def assign(step, preceding):
        key = step.code, tuple(sorted(step.feature_ids))
        decisions = []
        try:
            choice = choose_station(request, operations[step.code], machines, step.feature_ids,
                                    excluded=rejected[key], previous_station=preceding,
                                    active_stops=active_stops, decisions=decisions)
            return (*choice, tuple(decisions))
        except StationProblem as exc:
            old = previous.get(key)
            problems.append(exc.issue.model_copy(update={"operation_number": old.number if old else None,
                                                        "op_uid": old.op_uid if old else None,
                                                        "candidates": tuple(decisions)}))
            statuses.add(exc.status)
            return None

    sequence = []
    last_station = None
    transport = [code for code, row in operations.items() if _role(row) == "transfer"]
    for step in steps:
        selected = assign(step, last_station)
        if selected is None:
            continue
        station, why, refs, decisions = selected
        if last_station is not None and last_station != station:
            if len(transport) != 1:
                status = "needs_engineer" if transport else "blocked"
                statuses.add(status)
                problems.append(Issue(code="TRANSFER_PROCESS", message=f"Для передачи {last_station} → {station} "
                                      "нужна однозначная операция транспортирования.",
                                      source=SourceRef(file_id=request.operations_file, locator="Транспортирование")))
            else:
                movement = PlanStep(transport[0], (), "Передать деталь между рабочими местами, защитить поверхности.",
                                    f"Перемещение {last_station} → {station}.", ())
                move_choice = assign(movement, last_station)
                if move_choice is not None:
                    sequence.append((movement, *move_choice))
        sequence.append((step, station, why, refs, decisions))
        last_station = station
    if problems:
        return RouteOutput(context=request.context, status="blocked" if "blocked" in statuses else "needs_engineer",
                           operations=(), issues=tuple(problems))

    planned_steps = [item[0] for item in sequence]
    numbers = _numbers(planned_steps, request.previous_operations)
    uids = _uids(request.context.part_id, planned_steps)
    route = []
    for i, (step, station, reason, refs, decisions) in enumerate(sequence):
        row = operations[step.code]
        route.append(Operation(number=numbers[i], operation_code=step.code, workstation_id=station,
                               op_uid=uids[i], candidates=decisions,
                               feature_ids=step.feature_ids, setup=step.setup, rationale=f"{step.rationale} {reason}",
                               sources=tuple(dict.fromkeys((*step.sources, *refs))),
                               depends_on=(numbers[i - 1],) if i else (),
                               setup_min_per_batch=_norm(row, "setup_min_per_batch"), piece_min=_norm(row, "piece_min")))
    if request.feedback:
        def work_signature(op):
            return op.operation_code, op.workstation_id, op.feature_ids, op.setup

        if [work_signature(o) for o in route] == [work_signature(o) for o in request.previous_operations]:
            return RouteOutput(context=request.context, status="needs_engineer", operations=(), issues=request.feedback)
    return RouteOutput(context=request.context, status="proposed", operations=tuple(route))
