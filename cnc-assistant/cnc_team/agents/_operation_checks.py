"""Проверки выполнимости маршрута по номенклатуре учебного цеха A05."""
from collections import defaultdict
from math import hypot, isfinite
import re

from ..contracts import Feature, Issue, Operation, ReviewInput, SourceRef


ENGINEER_CODES = {
    "CATALOG_DATA", "UNKNOWN_FEATURE_KIND", "ACCESS_UNCONFIRMED",
    "GEOMETRY_CONFLICT", "UNMATCHED_REQUIREMENT",
}


def _ids(raw: str) -> list[str]:
    return [value.strip() for value in raw.split("|") if value.strip()]


def _role(row: dict[str, str]) -> str:
    method = row["method"].casefold().replace("ё", "е")
    name = row["operation_name"].casefold().replace("ё", "е")
    if method == "фрезерование":
        for word, role in (("карман", "pocket"), ("уступ", "ledge"), ("ступен", "counterbore"),
                           ("контур", "contour"), ("плоскост", "face")):
            if word in name:
                return role
    if method == "сверление":
        return "predrill" if "под развертывание" in name else "drill"
    return {"развертывание": "ream", "транспортирование": "transfer",
            "технический контроль": "inspect", "зачистка": "deburr"}.get(method, "unknown")


def _kind(feature: Feature) -> str:
    s = feature.kind.casefold()
    for words, kind in (
        (("цековк", "ступен", "counterbore"), "counterbore"),
        (("уступ", "ledge", "step"), "ledge"),
        (("карман", "pocket"), "pocket"),
        (("отверст", "hole"), "hole"),
        (("плоскост", "plane", "datum"), "plane"),
        (("габарит", "контур", "bounds", "envelope", "outline"), "body"),
    ):
        if any(word in s for word in words):
            return kind
    return "unknown"


_FEATURES = {
    "face": {"body", "plane"}, "contour": {"body", "plane"}, "drill": {"hole"},
    "predrill": {"hole"}, "ream": {"hole"}, "pocket": {"pocket"},
    "ledge": {"ledge"}, "counterbore": {"counterbore", "hole"},
}


def _issue(code, text, file_id, locator, op=None) -> Issue:
    return Issue(code=code, message=text, source=SourceRef(file_id=file_id, locator=locator),
                 operation_number=op.number if op else None)


def _side(text: str) -> str | None:
    text = text.casefold()
    upper = any(word in text for word in ("сверху", "верхн", "top", "upper"))
    lower = any(word in text for word in ("снизу", "нижн", "со стороны a", "bottom", "lower"))
    if upper == lower:
        return None
    return "top" if upper else "bottom"


def _approach(setup: str) -> str | None:
    # «Опереть на A» задаёт базу; только указания на доступ или вход задают сторону.
    directions = re.findall(
        r"(?:сверху|снизу|со стороны [аa]|\btop\b|\bbottom\b)",
        setup.casefold(),
    )
    return _side(" ".join(directions).replace("стороны а", "стороны a"))


def _feature_issues(op: Operation, role: str, feature: Feature, request: ReviewInput,
                    catalog_row: dict[str, str]) -> list[Issue]:
    kind = _kind(feature)
    if kind not in _FEATURES[role]:
        code = "UNKNOWN_FEATURE_KIND" if kind == "unknown" else "FEATURE_OPERATION_MISMATCH"
        return [_issue(code, f"{op.operation_code}: элемент {feature.feature_id} имеет вид «{feature.kind}». "
                       "Проверьте назначение и способ обработки.", feature.source.file_id,
                       feature.source.locator, op)]
    if role not in {"counterbore", "pocket", "ledge", "drill", "predrill", "ream"}:
        return []
    # У ступени отверстие может быть ссылкой на общую ось, уже обработанную сверху.
    if role == "counterbore" and kind == "hole" and feature.through:
        return []
    side = _side(feature.side)
    if side is None:
        return [_issue("ACCESS_UNCONFIRMED", f"Для {feature.feature_id} требуется уточнить сторону входа инструмента.",
                       feature.source.file_id, feature.source.locator, op)]
    expected = _side(catalog_row["operation_name"] + " " + catalog_row["note"])
    setup_side = _approach(op.setup)
    if (expected and side != expected) or (setup_side and setup_side != side):
        return [_issue("WRONG_ACCESS_SIDE", f"{op.operation_code}: сопоставьте сторону элемента "
                       f"{feature.feature_id} («{feature.side}») с установом «{op.setup}» и методом A05.",
                       request.operations_file, op.operation_code, op)]
    if kind in {"hole", "counterbore"} and feature.axis is not None:
        x, y, z = feature.axis
        if abs(z) < 1e-12 or hypot(x, y) > 1e-6 * abs(z):
            return [_issue("ACCESS_UNCONFIRMED", f"Ось {feature.feature_id} {feature.axis} наклонена. "
                           "Уточните ориентацию детали и доступ для осевого перехода.",
                           feature.source.file_id, feature.source.locator, op)]
    if feature.center_mm is not None and any(
        value < -1e-6 or value > limit + 1e-6
        for value, limit in zip(feature.center_mm, request.geometry.bounds_mm, strict=True)
    ):
        return [_issue("GEOMETRY_CONFLICT", f"Центр {feature.feature_id} {feature.center_mm} вне габаритов "
                       f"{request.geometry.bounds_mm} в системе баз A/B/C. Уточните привязку STEP.",
                       feature.source.file_id, feature.source.locator, op)]
    if feature.depth_mm is not None and feature.depth_mm > request.geometry.bounds_mm[2] + 1e-6:
        return [_issue("GEOMETRY_CONFLICT", f"Глубина элемента {feature.feature_id} больше габарита по Z.",
                       feature.source.file_id, feature.source.locator, op)]
    if kind == "pocket" and feature.center_mm and feature.dimensions_mm and len(feature.dimensions_mm) >= 2:
        # Для прямоугольного верхнего кармана размеры заданы по X/Y.
        for center, span, extent in zip(feature.center_mm[:2], feature.dimensions_mm[:2],
                                        request.geometry.bounds_mm[:2], strict=True):
            if center - span / 2 < -1e-6 or center + span / 2 > extent + 1e-6:
                return [_issue("GEOMETRY_CONFLICT", f"Границы кармана {feature.feature_id} выходят за "
                               "наружный контур. Сверьте привязку и тип элемента.",
                               feature.source.file_id, feature.source.locator, op)]
    return []


def _capacity_issue(request, op, machine, role):
    size = request.geometry.bounds_mm if role == "inspect" else request.job.stock_mm
    try:
        limits = tuple(float(machine[f"capacity_{axis}_mm"].replace(",", ".")) for axis in "xyz")
        if any(not isfinite(value) or value <= 0 for value in limits):
            raise ValueError
    except (KeyError, ValueError, AttributeError):
        return _issue("CATALOG_DATA", f"Для {op.workstation_id} нужны положительные рабочие габариты XYZ.",
                      request.equipment_file, op.workstation_id, op)
    if any(value > limit for value, limit in zip(size, limits, strict=True)):
        return _issue("CAPACITY_EXCEEDED", f"Габариты {size} мм превышают рабочие ходы {limits} мм "
                      f"на {op.workstation_id} при указанной ориентации XYZ.",
                      request.equipment_file, op.workstation_id, op)
    return None


def _position_issue(request, op, machine):
    # Погрешность позиционирования XY сравниваем только с координатными допусками.
    coordinates = [r for r in request.geometry.requirements
                   if r.feature_id in op.feature_ids and r.unit in {"mm", "мм"}
                   and re.match(r"^[xy] (оси|центра)$", r.parameter.casefold())
                   and isinstance(r.nominal, (float, int)) and r.upper is not None and r.lower is not None]
    if not coordinates:
        return None
    try:
        accuracy = float(machine["positioning_limit_mm"].replace(",", "."))
        if not isfinite(accuracy) or accuracy < 0:
            raise ValueError
    except (KeyError, AttributeError, ValueError):
        return _issue("CATALOG_DATA", f"Для {op.workstation_id} уточните предел позиционирования XY.",
                      request.equipment_file, op.workstation_id, op)
    for r in coordinates:
        if accuracy > min(r.upper - r.nominal, r.nominal - r.lower) + 1e-9:
            return _issue("POSITION_LIMIT", f"{op.workstation_id}: погрешность позиционирования {accuracy} мм "
                          f"не обеспечивает {r.requirement_id} ({r.lower}…{r.upper} мм при номинале {r.nominal}).",
                          request.equipment_file, op.workstation_id, op)
    return None


def check_operations(request: ReviewInput, machines: dict, operations: dict, transitions: dict) -> list[Issue]:
    issues = []
    if any(finished > blank + 1e-6 for finished, blank in
           zip(request.geometry.bounds_mm, request.job.stock_mm, strict=True)):
        issues.append(_issue("GEOMETRY_CONFLICT", "Габариты готовой детали превышают заготовку "
                             "в принятой ориентации XYZ. Проверьте размеры и ориентацию.",
                             request.job.source.file_id, request.job.source.locator))
    roles = {code: _role(row) for code, row in operations.items()}
    features = {f.feature_id: f for f in request.geometry.features}
    completed = defaultdict(set)
    last_access = {}
    previous_station = None
    transfer = False
    last_work = last_control = -1
    final_op = None
    for index, op in enumerate(request.route.operations):
        code, station = op.operation_code, op.workstation_id
        if code not in operations or station not in machines:
            missing_op = code not in operations
            key = code if missing_op else station
            issues.append(_issue("UNKNOWN_ASSIGNMENT", f"В справочнике A05 отсутствует {key}.",
                                 request.operations_file if missing_op else request.equipment_file, key, op))
            continue
        row, machine, role = operations[code], machines[station], roles[code]
        available = machine["available"].strip().casefold()
        if available not in {"yes", "no"}:
            issues.append(_issue("CATALOG_DATA", f"Уточните доступность {station} в A05.",
                                 request.equipment_file, station, op))
        elif available == "no":
            issues.append(_issue("MACHINE_UNAVAILABLE", f"{station} недоступен для операции {op.number}.",
                                 request.equipment_file, station, op))
        if code not in _ids(machine["operation_ids"]) or station not in _ids(row["machine_ids"]):
            issues.append(_issue("MACHINE_OPERATION_MISMATCH", f"Справочники A05 не разрешают выполнять "
                                 f"{code} на {station}.", request.operations_file, code, op))
        capacity = _capacity_issue(request, op, machine, role)
        if capacity:
            issues.append(capacity)
        transition_ids = _ids(row["transition_ids"])
        if not transition_ids or len(transition_ids) != len(set(transition_ids)) or any(
            tid not in transitions or transitions[tid]["operation_id"] != code for tid in transition_ids
        ):
            issues.append(_issue("CATALOG_DATA", f"Проверьте перечень переходов и их привязку к {code}.",
                                 request.operations_file, code, op))
        if role == "transfer":
            transfer = True
            continue
        if previous_station and previous_station != station and not transfer:
            issues.append(_issue("MISSING_TRANSFER", f"Вставьте операцию перемещения с {previous_station} "
                                 f"на {station} перед {op.number}.", request.operations_file, code, op))
        previous_station, transfer = station, False
        if role == "inspect":
            last_control, final_op = index, op
            continue
        last_work = index
        if role == "deburr":
            continue
        if role not in _FEATURES:
            issues.append(_issue("CATALOG_DATA", f"Способ обработки «{row['operation_name']}» "
                                 "требует технологического сопоставления.", request.operations_file, code, op))
            continue
        if role in {"pocket", "ledge", "counterbore", "drill", "predrill", "ream"}:
            positioning = _position_issue(request, op, machine)
            if positioning:
                issues.append(positioning)
        if not op.feature_ids:
            issues.append(_issue("MISSING_TARGET", f"Укажите обрабатываемый элемент для {code}.",
                                 request.operations_file, code, op))
        for fid in op.feature_ids:
            feature = features[fid]
            feature_issues = _feature_issues(op, role, feature, request, row)
            issues.extend(feature_issues)
            if role == "ream":
                # Условие «После OP…» указывает код операции из A05, а номер в МК свободный.
                required = re.search(r"после\s+(OP\d+)", row["note"], re.I)
                predecessors = completed[fid]
                valid = required[1].upper() in predecessors if required else any(
                    roles[prev] == "predrill" for prev in predecessors)
                if not valid:
                    hint = required[1].upper() if required else "подготовительное сверление"
                    issues.append(_issue("MISSING_PREDRILL", f"Перед {code} для {fid} выполните {hint} "
                                         "на той же оси.", request.operations_file, code, op))
                previous_side = last_access.get((fid, required[1].upper())) if required else None
                current_side = _approach(op.setup) or _side(feature.side)
                if not feature_issues and valid and previous_side and current_side and previous_side != current_side:
                    issues.append(_issue("WRONG_ACCESS_SIDE", f"{fid}: проверьте сторону подготовительного "
                                         "сверления и подход развёртки.", request.operations_file, code, op))
            completed[fid].add(code)
            last_access[fid, code] = _approach(op.setup) or _side(feature.side)
        if role == "counterbore":
            stepped = [features[fid] for fid in op.feature_ids if _kind(features[fid]) == "counterbore"]
            if not stepped:
                issues.append(_issue("MISSING_COUNTERBORE", f"В {code} нужна нижняя ступень на подтверждённой оси. "
                                     "Одна сквозная цилиндрическая грань ступень не подтверждает.",
                                     request.operations_file, code, op))
            holes = [f for f in features.values() if _kind(f) == "hole" and f.through]
            for step in stepped:
                if step.center_mm is None or not any(
                    f.center_mm and hypot(f.center_mm[0] - step.center_mm[0],
                                          f.center_mm[1] - step.center_mm[1]) <= 1e-6 for f in holes
                ):
                    issues.append(_issue("GEOMETRY_CONFLICT", f"Для ступени {step.feature_id} подтвердите "
                                         "совпадение номинальной оси с осью сквозного отверстия в STEP.",
                                         step.source.file_id, step.source.locator, op))

    if final_op is None or last_control < last_work:
        issues.append(_issue("MISSING_FINAL_CONTROL", "После обработки требуется самостоятельная операция "
                             "технического контроля.", "A04", "U04", final_op))
    required_features = {req.feature_id for req in request.geometry.requirements}
    for fid in sorted(required_features & features.keys()):
        feature = features[fid]
        kind = _kind(feature)
        done = {roles[code] for code in completed[fid]}
        expected = {role for role, kinds in _FEATURES.items() if kind in kinds}
        expected.discard("predrill")
        if kind == "hole":
            expected.discard("counterbore")
        if not expected:
            issues.append(_issue("UNKNOWN_FEATURE_KIND", f"Уточните способ обработки {fid} "
                                 f"(«{feature.kind}»).", feature.source.file_id, feature.source.locator))
        elif done.isdisjoint(expected):
            issues.append(_issue("MISSING_FEATURE_OPERATION", f"Для {fid} («{feature.kind}») нет операции, "
                                 "получающей требуемую геометрию.", feature.source.file_id, feature.source.locator))
        if kind == "body" and not done.isdisjoint(expected):
            stock, bounds = request.job.stock_mm, request.geometry.bounds_mm
            needed = set()
            if stock[2] > bounds[2] + 1e-6:
                needed.add("face")
            if any(stock[i] > bounds[i] + 1e-6 for i in (0, 1)):
                needed.add("contour")
            # Операция может ссылаться непосредственно на базовую плоскость, а не на весь габарит.
            plane_roles = {roles[code] for pid, ops in completed.items()
                           if _kind(features[pid]) == "plane" for code in ops}
            if needed - done - plane_roles:
                issues.append(_issue("MISSING_STOCK_REMOVAL", f"Для {fid} проверьте обработку припуска "
                                     f"заготовки {stock} мм до габарита {bounds} мм.",
                                     feature.source.file_id, feature.source.locator))
    for rid in request.geometry.unmatched_requirement_ids:
        issues.append(_issue("UNMATCHED_REQUIREMENT", f"Требование {rid} не сопоставлено с геометрией.",
                             "A02", rid))
    return issues
