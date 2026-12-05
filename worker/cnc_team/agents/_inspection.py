"""Составление плана итогового контроля по требованиям A02 и средствам A06."""
from decimal import Decimal, InvalidOperation
import re

from ..contracts import Feature, Inspection, Issue, Requirement, ReviewInput, SourceRef
from ._geometry_requirements import center_offset_error, offset_reference, special_process


ENGINEER_CODES = {
    "A02_INCOMPLETE", "A02_MISMATCH", "A02_UNSUPPORTED", "INSPECTION_MEANS_UNKNOWN",
    "INSPECTION_RANGE", "INSPECTION_METHOD", "INSPECTION_UNCERTAINTY", "INSPECTION_RESOLUTION",
    "GEOMETRY_A02_MISMATCH",
}
Catalog = dict[str, dict[str, str]]
_NUMBER = r"\d+(?:[.,]\d+)?"
_RANGE = re.compile(rf"({_NUMBER})\s*(?:…|\.\.\.|[-–—])\s*({_NUMBER})\s*(мм|мкм)", re.I)
_ENVELOPE = re.compile(rf"({_NUMBER})\s*[×хx]\s*({_NUMBER})\s*[×хx]\s*({_NUMBER})\s*мм", re.I)
_UNCERTAINTY = re.compile(
    rf"\bрасширенная\s+(?:погрешность|неопредел[её]нность)(?:\s+в учебном примере)?"
    rf"\s*[:=]?\s*±?\s*({_NUMBER})\s*(мкм|мм)\b", re.I)
_GRADUATION = re.compile(
    rf"\b(?:шаг(?:\s+отсч[её]та)?|цена\s+деления)\s*[:=]?\s*([+-]?{_NUMBER})\s*(мм|мкм|mm|um|[µμ]m)\b", re.I)
_SCALE_MM = {"mm": Decimal(1), "um": Decimal("0.001")}
_STEP_DIAMETERS = {"диаметр ступени", "диаметр цековки"}
_STEP_DEPTHS = {"глубина ступени", "глубина цековки", "глубина от низа", "глубина от нижней плоскости"}


def _words(text: str) -> str:
    return " ".join(text.replace("_", " ").casefold().split())


def _decimal(text: object) -> Decimal:
    value = Decimal(str(text).strip().replace(",", "."))
    if not value.is_finite():
        raise ValueError("нечисловая величина")
    return value


def _unit(text: str | None) -> str:
    normalized = _words(text or "")
    return {"мм": "mm", "мкм": "um", "μm": "um"}.get(normalized, normalized)


def _number_agrees(value: object, expected: Decimal | None) -> bool:
    if expected is None or value is None:
        return expected is None and value is None
    try:
        return abs(_decimal(value) - expected) <= Decimal("1e-9")
    except (InvalidOperation, ValueError):
        return False


def _disagreement(req: Requirement, row: dict[str, str], part_id: str) -> str:
    """Пределы в сообщениях абсолютные. В CSV допуски заданы отклонениями от номинала."""
    parameter = _words(row["parameter"])
    datum_ids = tuple(x.strip() for x in row["reference_bases"].split("|") if x.strip())
    fields = (
        ("деталь", row["part_id"], part_id),
        ("элемент", req.feature_id, row["element_id"]),
        ("параметр", _words(req.parameter), parameter),
        ("базы", req.datum_ids, datum_ids),
        ("единица", _unit(req.unit), _unit(row["unit"])),
        ("средство контроля", req.instrument_id, row["measurement_id"].strip() or None),
    )
    for field, actual, required in fields:
        if actual != required:
            return field
    nominal = row["nominal_or_limit"].strip()
    if not nominal:
        raise ValueError("отсутствует номинал или предел")
    low, high = row["lower_deviation"].strip(), row["upper_deviation"].strip()
    lower = upper = None
    if row["unit"].strip() or low or high:
        expected = _decimal(nominal)
        if not _number_agrees(req.nominal, expected):
            return "номинал"
        if low or high:
            lower = expected + _decimal(low) if low else None
            upper = expected + _decimal(high) if high else None
        elif "макс" in parameter.split():
            upper = expected
        elif "мин" in parameter.split():
            lower = expected
        else:
            raise ValueError("у числового номинала отсутствуют отклонения и признак предельного значения")
    elif str(req.nominal) != nominal:
        return "обозначение"
    if not _number_agrees(req.lower, lower) or not _number_agrees(req.upper, upper):
        return "абсолютные пределы"
    return ""


def _geometry_error(req: Requirement, feature: Feature, row: dict[str, str], bounds: tuple[float, ...]) -> str:
    """Сверяем только однозначно подписанные длины и координаты в общей системе A/B/C."""
    if _unit(req.unit) != "mm":
        return ""
    parameter = _words(req.parameter)
    if parameter == "диаметр" or parameter in _STEP_DIAMETERS:
        value = feature.diameter_mm
    elif parameter == "глубина от верха" or parameter in _STEP_DEPTHS:
        value = feature.depth_mm
    elif parameter in ("x центра", "y центра", "z центра", "x оси", "y оси", "z оси") and feature.center_mm is not None:
        coordinate = parameter[0]
        axis = "xyz".index(coordinate)
        # U01 совмещает начало системы модели с базами B по X и C по Y.
        # Размер от другой базы можно сверить лишь при явной общей привязке.
        position = row.get(coordinate + "_mm")
        if position and (req.nominal is None or not _number_agrees(position, _decimal(req.nominal))):
            return ""
        origin_base = {"x": "B", "y": "C", "z": "A"}[coordinate]
        if not position and req.datum_ids != (origin_base,):
            return ""
        # Координата точки на наклонной оси зависит от сечения. Для неё нужна
        # привязка к указанной в A02 плоскости измерения.
        if parameter.endswith("оси") and (feature.axis is None or abs(feature.axis[axis]) > 1e-9):
            if not _number_agrees(row.get("z_mm"), _decimal(feature.center_mm[2])):
                return ""
        value = feature.center_mm[axis]
    elif _words(row.get("feature_type", "")) == "габарит" and parameter in ("габарит x", "габарит y", "габарит z", "толщина z"):
        value = bounds["xyz".index(parameter[-1])]
    else:
        return ""
    if value is None:
        return ""
    epsilon = 1e-9
    if ((req.lower is not None and value < req.lower - epsilon)
            or (req.upper is not None and value > req.upper + epsilon)):
        limits = ", ".join(bound for bound in (
            f"от {req.lower:g}" if req.lower is not None else "",
            f"до {req.upper:g}" if req.upper is not None else "",
        ) if bound)
        return (f"{feature.feature_id}, {req.parameter}: в STEP ({feature.source.locator}) {value:g} мм, "
                f"по A02 {req.requirement_id} допустимо {limits} мм. Проверьте привязку поверхности и баз.")
    return ""


def _method(req: Requirement, row: dict[str, str], instrument: dict[str, str]) -> str | None:
    """Обозначение прибора берём из A02, а способ измерения — по его типу и параметру."""
    description = _words(instrument["description"])
    parameter = _words(req.parameter)
    locator = row["locator"].strip().rstrip(".")
    if "профилометр" in description and parameter.startswith("ra "):
        return f"Измерить Ra щупом профилометра. Поверхность — {locator}."
    if "нутромер" in description and parameter == "диаметр":
        return "Измерить внутренний диаметр нутромером."
    if "микрометр" in description and parameter.startswith("толщина"):
        return "Измерить расстояние между противоположными плоскостями микрометром."
    if "штангенциркуль" in description and parameter.startswith(("габарит", "толщина", "длина", "ширина")):
        return f"Измерить параметр «{req.parameter}» штангенциркулем."
    if "координатно-измерительная" in description:
        if parameter == "обозначение базы":
            return f"Идентифицировать базовую поверхность {req.nominal} в системе координат КИМ."
        if parameter.startswith("плоскостность"):
            return "Измерить точки поверхности на КИМ и определить отклонение от плоскостности."
        if parameter == "диаметр":
            return "Построить цилиндр по точкам отверстия на КИМ и определить его диаметр."
        if parameter in _STEP_DIAMETERS:
            return "Построить цилиндр по точкам стенки ступени на КИМ и определить его диаметр."
        if reference := offset_reference(req.parameter):
            return (f"В системе баз A02 определить на КИМ центры {req.feature_id} и {reference} "
                    "в плоскости XY. Вычислить смещение √(ΔX² + ΔY²) и сравнить с пределом.")
        if parameter.endswith((" оси", " центра")):
            return f"Определить на КИМ координату «{req.parameter}» относительно баз из A02."
        if parameter.startswith("радиус"):
            return "Построить дуги скруглений по точкам на КИМ и измерить их радиусы."
        if parameter.startswith(("ширина", "длина", "глубина", "габарит", "толщина", "высота")):
            return f"Измерить «{req.parameter}» по поверхностям элемента на КИМ."
    if _words(instrument["category"]) == "средство осмотра" and not req.unit:
        return f"Осмотреть {req.feature_id} и проверить «{req.parameter}» визуально."
    return None


def _range_error(req: Requirement, feature: Feature, instrument: dict[str, str],
                 bounds: tuple[float, ...]) -> str:
    description = instrument["description"]
    span = _RANGE.search(description)
    name = _words(description)
    if not span and req.unit and any(t in name for t in ("профилометр", "нутромер", "микрометр", "штангенциркуль")):
        return "В A06 отсутствует распознаваемый диапазон измерения прибора."
    if span and req.unit:
        minimum, maximum = _decimal(span[1]), _decimal(span[2])
        if _unit(span[3]) != _unit(req.unit):
            return "Единица диапазона прибора отличается от единицы требования."
        limits = [v for v in (req.lower, req.upper) if v is not None]
        if any(not minimum <= _decimal(v) <= maximum for v in limits):
            return f"Пределы требования выходят за диапазон {span[0]}."
    envelope = _ENVELOPE.search(description)
    if "координатно-измерительная" in name:
        if req.unit and _unit(req.unit) != "mm":
            return "Для этого линейного измерения на КИМ нужны единицы длины в мм."
        if not envelope:
            return "В A06 отсутствует измерительный объём КИМ."
    if envelope and any(_decimal(size) > _decimal(limit) for size, limit in zip(bounds, envelope.groups())):
        return f"Габариты детали превышают измерительный объём {envelope[0]}."
    if "отверсти" in _words(feature.kind) or _words(feature.kind) == "hole":
        probe_min = re.search(rf"отверст\w*\s*≥\s*({_NUMBER})\s*мм", instrument["note"], re.I)
        if probe_min and (feature.diameter_mm is None or _decimal(feature.diameter_mm) < _decimal(probe_min[1])):
            return f"Доступ щупа не подтверждён. По A06 нужен диаметр от {probe_min[1]} мм."
    return ""


def _resolution_error(req: Requirement, instrument: dict[str, str]) -> str:
    unit = _unit(req.unit)
    if req.lower is None or req.upper is None or unit not in _SCALE_MM:
        return ""
    graduation = _GRADUATION.search(f"{instrument['description']} {instrument['note']}")
    if not graduation:
        return ""
    step = _decimal(graduation[1]) * _SCALE_MM[_unit(graduation[2])] / _SCALE_MM[unit]
    width = _decimal(req.upper) - _decimal(req.lower)
    if step <= 0:
        return "Уточните шаг отсчёта прибора в A06. Требуется положительная величина."
    if step <= width:
        return ""
    label = "мм" if unit == "mm" else "мкм"
    step_text = format(step.normalize(), "f").replace(".", ",")
    width_text = format(width.normalize(), "f").replace(".", ",")
    return (f"Шаг отсчёта {step_text} {label} превышает поле допуска "
            f"{width_text} {label}. Подтвердите подходящее средство контроля.")


def _uncertainty_error(req: Requirement, instrument: dict[str, str]) -> str:
    """Проверяем, может ли интервал показания ±U целиком поместиться между пределами A02."""
    unit = _unit(req.unit)
    if req.lower is None or req.upper is None or unit not in {"mm", "um"}:
        return ""
    match = _UNCERTAINTY.search(f"{instrument['description']} {instrument['note']}")
    if not match:
        return ""
    uncertainty = _decimal(match[1]) * _SCALE_MM[_unit(match[2])] / _SCALE_MM[unit]
    low, high = _decimal(req.lower), _decimal(req.upper)
    if 2 * uncertainty <= high - low:
        return ""
    label = "мм" if unit == "mm" else "мкм"
    lower, upper, error = (format(value, "f").replace(".", ",") for value in (low, high, uncertainty))
    return (f"{req.feature_id}, {req.parameter} (A02, {req.requirement_id}). "
            f"Требуемые пределы от {lower} до {upper} {label}. "
            f"Для {req.instrument_id} в A06 указана расширенная погрешность ±{error} {label}. "
            "Ни при одном показании весь интервал измерения не помещается в эти пределы. "
            "Какой способ контроля или правило приёмки применить?")


def plan_inspections(request: ReviewInput, machines: Catalog, operations: Catalog, resources: Catalog,
                     requirements_rows: Catalog) -> tuple[list[Inspection], list[Issue]]:
    checks, issues = [], []
    required = {req.requirement_id: req for req in request.geometry.requirements}
    features = {feature.feature_id: feature for feature in request.geometry.features}
    controls = [op for op in request.route.operations
                if _words(operations.get(op.operation_code, {}).get("method", "")) == "технический контроль"]
    control_number = controls[-1].number if controls else None

    def issue(code, message, file_id, locator, number=control_number):
        issues.append(Issue(code=code, message=message, source=SourceRef(file_id=file_id, locator=locator),
                            operation_number=number))

    if not required or request.geometry.unmatched_requirement_ids:
        issue("A02_INCOMPLETE", "Для контроля нужны требования с подтверждённой поверхностью.",
              "A02", ", ".join(request.geometry.unmatched_requirement_ids) or "требования детали")
        return checks, issues
    if request.requirement_scope == "whole_part":
        missing = sorted(set(requirements_rows) - set(required))
        if missing:
            issue("A02_INCOMPLETE", "В сведениях о детали отсутствуют требования " + ", ".join(missing) + ".",
                  "A02", ", ".join(missing))
    if not controls:
        issue("INSPECTION_ASSIGNMENT", "Добавьте в маршрут отдельную операцию технического контроля.",
              request.operations_file, "Технический контроль")
        return checks, issues
    for key, req in required.items():
        row = requirements_rows.get(key)
        if row is None:
            issue("A02_MISMATCH", f"Требование {key} отсутствует в A02.", "A02", key)
            continue
        try:
            difference = _disagreement(req, row, request.context.part_id)
        except (KeyError, InvalidOperation, ValueError) as exc:
            issue("A02_UNSUPPORTED", f"{key}: проверьте запись A02 ({exc}).", "A02", key)
            continue
        if difference:
            issue("A02_MISMATCH", f"{key}: поле «{difference}» в сообщении расходится с A02.", "A02", key)
            continue
        if special := special_process(row.get("feature_type", ""), row["locator"], req.parameter, row.get("note", "")):
            issue("A02_UNSUPPORTED", f"{key}: подтвердите переход и контроль для «{special}».", "A02", key)
            continue
        feature = features[req.feature_id]
        geometry_error = (center_offset_error(req, features)
                          or _geometry_error(req, feature, row, request.geometry.bounds_mm))
        if geometry_error:
            issue("GEOMETRY_A02_MISMATCH", geometry_error, "A02", key)
            continue
        instrument_id = req.instrument_id
        instrument = resources.get(instrument_id)
        if not instrument or _words(instrument["category"]) not in {"средство измерений", "средство осмотра"}:
            issue("INSPECTION_MEANS_UNKNOWN", f"{key}: в A06 отсутствует назначенное средство {instrument_id}.",
                  request.resources_file, instrument_id or key)
            continue
        if instrument.get("available", "yes").casefold() != "yes":
            issue("INSPECTION_MEANS_UNKNOWN", f"{key}: предписанное средство {instrument_id} недоступно.",
                  request.resources_file, instrument_id)
            continue
        assigned = next((op for op in reversed(controls)
                         if (not op.feature_ids or req.feature_id in op.feature_ids)
                         and op.workstation_id in {v.strip() for v in instrument["machine_ids"].split("|")}
                         and instrument_id in {v.strip() for v in operations[op.operation_code]["measurement_ids"].split("|")}
                         and machines.get(op.workstation_id, {}).get("available", "").casefold() == "yes"), None)
        if assigned is None:
            issue("INSPECTION_ASSIGNMENT", f"{key}: назначьте контроль {req.feature_id} на рабочем месте "
                  f"с доступным средством {instrument_id}.", request.resources_file, instrument_id)
            continue
        error = _range_error(req, feature, instrument, request.geometry.bounds_mm)
        if error:
            issue("INSPECTION_RANGE", f"{key}, {instrument_id}: {error}", request.resources_file, instrument_id, assigned.number)
            continue
        method = _method(req, row, instrument)
        if not method:
            issue("INSPECTION_METHOD", f"{key}: подтвердите метод проверки «{req.parameter}» "
                  f"средством {instrument_id}.", request.resources_file, instrument_id, assigned.number)
            continue
        error = _resolution_error(req, instrument)
        if error:
            issue("INSPECTION_RESOLUTION", f"{key}, {instrument_id}: {error}", request.resources_file,
                  instrument_id, assigned.number)
            continue
        error = _uncertainty_error(req, instrument)
        if error:
            issue("INSPECTION_UNCERTAINTY", error, request.resources_file, instrument_id, assigned.number)
            continue
        checks.append(Inspection(operation_number=assigned.number, requirement_id=key,
                                 instrument_id=instrument_id, method=method, lower=req.lower,
                                 upper=req.upper, unit=req.unit,
                                 sources=(SourceRef(file_id="A02", locator=key),
                                          SourceRef(file_id=request.resources_file, locator=instrument_id),
                                          SourceRef(file_id=request.operations_file, locator=assigned.operation_code))))
    if not issues:
        covered = {check.operation_number for check in checks}
        for op in controls:
            if op.number not in covered:
                issue("INSPECTION_ASSIGNMENT", f"Операции {op.number} не назначено ни одного параметра "
                      "контроля. Уточните её назначение в маршруте.", request.operations_file,
                      op.operation_code, op.number)
    return checks, issues
