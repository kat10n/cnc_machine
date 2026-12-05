"""Агент 2. Сопоставление элементов тела STEP с требованиями одного комплекта A02."""
from collections import defaultdict
from dataclasses import replace
from math import isclose
import re

from ..contracts import Feature, GeometryInput, GeometryOutput, Issue, SizeMM, SourceRef
from ..runtime import RunFiles
from ._geometry_requirements import DrawingRow, center_offset_error, offset_reference, read_requirements, special_process, words
from ._step_geometry import EPS, Candidate, StepGeometry, read_step


# Разрешение для координат привязки в общей системе STEP/A02. Допуск готового
# размера задаёт A02: например, 0/+0,015 мм остаётся отдельным полем контроля.
LOCATOR_TOL_MM = 0.001
_AXES = "xyz"
_BOTTOM = ("снизу", "нижней", "со стороны z=0")
_TOP = ("сверху", "верхней", "со стороны z=t")


def _near(a: float, b: float) -> bool:
    return isclose(a, b, rel_tol=0.0, abs_tol=LOCATOR_TOL_MM)


def _family(label: str) -> str | None:
    if "цеков" in label or "ступенчат" in label or "цилиндрическая ступень" in label:
        return "counterbore"
    for term, family in (("отверст", "hole"), ("карман", "pocket"), ("уступ", "ledge"),
                         ("габарит", "body"), ("базов", "plane")):
        if term in label:
            return family
    return None


def _side_conflict(row: DrawingRow, candidate: Candidate) -> bool:
    if candidate.family not in {"hole", "counterbore", "ledge", "pocket"}:
        return False
    text = row.feature_type + " " + row.locator
    if ("сквозн" in row.feature_type and candidate.through is not True
            or "глух" in row.feature_type and candidate.through is not False):
        return True
    side = words(candidate.side)
    if candidate.family in {"hole", "counterbore"}:
        named = re.search(r"\b([xy](?:min|max))\b", text)
        if ((named and named[1] not in side)
                or ("боков" in text and _axis_parallel(candidate.axis, 2))):
            return True
    return ((any(term in text for term in _BOTTOM)
             and not any(term in side for term in ("снизу", "нижн")))
            or (any(term in text for term in _TOP)
                and not any(term in side for term in ("сверху", "верхн"))))


def _drawing_entry(candidate: Candidate, rows: list[DrawingRow]) -> Candidate:
    # STEP привязывает сквозной канал к кромке с большей координатой.
    # A02 может задавать противоположную кромку словами или её координатой.
    if candidate.family != "hole" or not candidate.through or not candidate.depth_mm:
        return candidate
    axis = next((i for i in range(3) if _axis_parallel(candidate.axis, i)), None)
    if axis is None:
        return candidate
    low = candidate.center_mm[axis] - candidate.depth_mm
    terms = _BOTTOM if axis == 2 else (f"{_AXES[axis]}min",)
    if any((row.point[axis] is not None and _near(row.point[axis], low))
           or any(term in row.locator or term in row.feature_type for term in terms) for row in rows):
        point = list(candidate.center_mm)
        point[axis] = low
        side = "Вход снизу" if axis == 2 else f"Вход со стороны {_AXES[axis].upper()}min"
        return replace(candidate, side=side, center_mm=tuple(point))
    return candidate


def _axis_parallel(axis: tuple[float, ...] | None, i: int) -> bool:
    return axis is not None and abs(abs(axis[i]) - 1.0) <= 1e-8


def _points_match(row: DrawingRow, c: Candidate) -> bool:
    coords = {i: value for i, value in enumerate(row.point) if value is not None}
    if not coords:
        return True
    point = c.center_mm
    if point is None:
        return False
    if c.family == "plane":
        # Положение базовой плоскости задают её нормаль и смещение по нормали.
        named = re.search(r"\b([xyz])\s*=\s*([-+]?\d+(?:[.,]\d+)?)", row.locator)
        if named:
            i = _AXES.index(named[1])
            if i not in coords or not _near(coords[i], float(named[2].replace(",", "."))):
                return False
            axes = [i]
        else:
            axes = list(coords)
        if c.axis and (("нижняя плоскость" in row.locator and c.axis[2] >= 0)
                       or ("верхняя плоскость" in row.locator and c.axis[2] <= 0)):
            return False
        return any(i in coords and _axis_parallel(c.axis, i) and _near(point[i], coords[i])
                   for i in axes)
    if c.family == "body":
        return all(any(_near(point[i] + sign * c.dimensions_mm[i] / 2, coordinate)
                       for sign in (-1, 1)) for i, coordinate in coords.items())
    for i, coordinate in coords.items():
        value = point[i]
        if c.family == "ledge" and i < 2:
            # У торца Xmax координата A02 указывает на стенку уступа, т.е.
            # внутренний край его пола. Аналогично для остальных сторон.
            edge = re.search(rf"{_AXES[i]}\s*(max|min)", row.locator)
            if edge:
                value += (-1 if edge[1] == "max" else 1) * c.dimensions_mm[i] / 2
        if not _near(coordinate, value):
            return False
    return True


def _design_dimension(parameter: str, candidate: Candidate):
    """Возвращает размер проектной геометрии в мм для поддерживаемых полей A02."""
    dims, center = candidate.dimensions_mm, candidate.center_mm
    if "диаметр" in parameter:
        return candidate.diameter_mm
    if "глубина" in parameter:
        return candidate.depth_mm
    if "радиус" in parameter and "скругл" in parameter:
        return candidate.corner_radius_mm
    dim_axis = re.fullmatch(r"(?:габарит|толщина|ширина|длина) ([xyz])", parameter)
    end_axis = re.fullmatch(r"ширина от торца ([xyz])(?:max|min)", parameter)
    if dim_axis or end_axis:
        axis = _AXES.index((dim_axis or end_axis)[1])
        return dims[axis] if dims and axis < len(dims) else None
    if parameter in ("x центра", "y центра", "z центра", "x оси", "y оси", "z оси"):
        return center[_AXES.index(parameter[0])] if center else None
    return None


def _agrees(row: DrawingRow, candidate: Candidate) -> bool:
    if _side_conflict(row, candidate) or not _points_match(row, candidate):
        return False
    if candidate.family in ("hole", "counterbore"):
        axis = re.search(r"ось параллельна\s+([xyz])\b", row.locator)
        if axis and not _axis_parallel(candidate.axis, _AXES.index(axis[1])):
            return False
    req = row.requirement
    parameter = words(req.parameter)
    if parameter == "обозначение базы":
        return req.nominal == req.feature_id
    # A02 задаёт план измерения Ra и плоскостности. Номинальная модель не
    # содержит результата измерения шероховатости или отклонения формы.
    unit = words(req.unit or "")
    if parameter.startswith("ra "):
        return unit in {"um", "μm", "мкм"}
    if parameter.startswith("плоскостность "):
        return unit in {"mm", "мм"}
    if unit not in ("mm", "мм"):
        return False
    if offset_reference(req.parameter):
        # Check the distance once both independently matched STEP features are known.
        return candidate.family in {"hole", "counterbore"}
    value = _design_dimension(parameter, candidate)
    if value is None:
        return False
    epsilon = 1e-8
    return ((req.lower is None or value >= req.lower - epsilon)
            and (req.upper is None or value <= req.upper + epsilon))


def _has_location(rows: list[DrawingRow], candidate: Candidate) -> bool:
    coords = {i for row in rows for i, x in enumerate(row.point) if x is not None}
    if candidate.family in {"hole", "counterbore"}:
        return all(i in coords or _axis_parallel(candidate.axis, i) for i in range(3))
    if candidate.family == "pocket":
        return {0, 1} <= coords
    return bool(coords)


def _ledge_extent(rows: list[DrawingRow], candidate: Candidate, body: Candidate) -> bool:
    for row in rows:
        end = re.search(r"\b([xy])\s*(max|min)\b", row.locator)
        if end:
            i = _AXES.index(end[1])
            sign = 1 if end[2] == "max" else -1
            edge = candidate.center_mm[i] + sign * candidate.dimensions_mm[i] / 2
            outer = body.center_mm[i] + sign * body.dimensions_mm[i] / 2
            if not _near(edge, outer):
                return False
        full = re.search(r"по всей (?:длине|ширине)\s+([xy])\b", row.locator)
        if full:
            i = _AXES.index(full[1])
            if not _near(candidate.dimensions_mm[i], body.dimensions_mm[i]):
                return False
    return True


def _candidates(rows: list[DrawingRow], shape: StepGeometry) -> tuple[list[int], str]:
    # A02 labels roughness and form tolerance as requirements on an existing feature.
    # Other unidentified feature types must not silently inherit its classification.
    for row in rows:
        special = special_process(row.feature_type, row.locator, row.requirement.parameter, row.note)
        if special:
            return [], (f"{row.requirement.requirement_id}: «{special}» требует отдельного перехода "
                        "и контроля. Уточните способ обработки этого элемента")
    feature_types = {row.feature_type for row in rows} - {"шероховатость", "допуск формы", "расположение"}
    families = {_family(label) for label in feature_types}
    if None in families:
        return [], "неизвестный вид элемента A02: " + ", ".join(sorted(feature_types))
    if len(families) != 1:
        return [], "уточните тип поверхности по чертежу и A02"
    family = families.pop()
    oriented = {i: _drawing_entry(c, rows) for i, c in enumerate(shape.candidates) if c.family == family}
    candidates = [i for i, candidate in oriented.items() if _has_location(rows, candidate)]
    if oriented and not candidates:
        return [], "в A02 не хватает координат для идентификации поверхности"
    if family == "ledge":
        body = next(c for c in shape.candidates if c.family == "body")
        candidates = [i for i in candidates if _ledge_extent(rows, oriented[i], body)]
    for row in rows:
        remaining = [i for i in candidates if _agrees(row, oriented[i])]
        if not remaining:
            req = row.requirement
            message = (f"нет соответствия по {req.requirement_id} ({row.locator}, "
                       f"{req.parameter} {req.nominal} {req.unit or ''}); "
                       "сверьте тип, сторону, координаты, размер, единицы и базы STEP/A02")
            return [], message
        candidates = remaining
    if len(candidates) > 1:
        alternatives = ", ".join(shape.candidates[i].locator for i in candidates)
        return candidates, "несколько соответствующих поверхностей STEP: " + alternatives
    return candidates, ""


def _as_feature(key: str, candidate: Candidate, file_id: str) -> Feature:
    return Feature(feature_id=key, kind=candidate.kind, side=candidate.side,
                   source=SourceRef(file_id=file_id, locator=candidate.locator),
                   center_mm=candidate.center_mm, axis=candidate.axis,
                   diameter_mm=candidate.diameter_mm, depth_mm=candidate.depth_mm,
                   through=candidate.through, dimensions_mm=candidate.dimensions_mm,
                   min_corner_radius_mm=candidate.min_corner_radius_mm)


def finished_size_issue(files: RunFiles, bounds_mm: SizeMM) -> Issue | None:
    """Сверяет номинальные габариты по XYZ с заданием зарегистрированной версии."""
    job = files.manifest.job
    assignment = files.manifest.files.get("A03")
    # Автономный выпуск карт может получить только снимок задания из манифеста.
    # Если исходный A03 доступен, проверяем, что снимок относится к этому файлу.
    if assignment is not None and (files.root / assignment.path).is_file():
        files.read("A03")
    differences = []
    for axis, assigned, measured in zip("XYZ", job.finished_mm, bounds_mm, strict=True):
        if not isclose(assigned, measured, rel_tol=0, abs_tol=EPS):
            differences.append(f"По оси {axis} в A03 указано {assigned:.12g} мм, "
                               f"в A01 (STEP) — {measured:.12g} мм.")
    if not differences:
        return None
    return Issue(code="FINISHED_SIZE_MISMATCH", source=SourceRef(file_id="A03", locator="Габариты детали"),
                 message=" ".join(["Расходятся габариты готовой детали.", *differences,
                                   "Какую редакцию задания и модели следует использовать?"]))


def run(request: GeometryInput, *, files: RunFiles) -> GeometryOutput:
    shape = read_step(files.read(request.step_file))
    rows = read_requirements(files, request.requirements_file, request.context.part_id)
    groups = defaultdict(list)
    for row in rows:
        groups[row.requirement.feature_id].append(row)

    questions = list(shape.questions)
    if issue := finished_size_issue(files, shape.bounds_mm):
        questions.append(issue.message)
    matches = {}
    rejected = set()
    considered = set()
    for key, group in groups.items():
        candidates, reason = _candidates(group, shape)
        considered.update(candidates)
        if reason:
            questions.append(f"{key}: {reason}.")
            rejected.add(key)
        else:
            matches[key] = candidates[0]

    # Один геометрический элемент не может получить два обозначения на основе порядка строк.
    owners = defaultdict(list)
    for key, index in matches.items():
        owners[index].append(key)
    for index, keys in owners.items():
        if len(keys) > 1:
            rejected.update(keys)
            questions.append(f"{', '.join(keys)}: обозначения претендуют на один элемент "
                             f"STEP ({shape.candidates[index].locator}). Проверьте привязку A02.")

    # Построение системы баз начинается с независимых баз. Цикл A → B → A
    # или ссылка на непривязанную плоскость не задают систему координат.
    datum_dependencies = {
        key: {base for row in groups[key] if words(row.requirement.parameter) == "обозначение базы"
              for base in row.requirement.datum_ids}
        for key, index in matches.items() if key not in rejected and shape.candidates[index].family == "plane"
    }
    datums = set()
    while ready := {key for key, refs in datum_dependencies.items() if key not in datums and refs <= datums}:
        datums.update(ready)
    for key, group in groups.items():
        missing = {base for row in group for base in row.requirement.datum_ids} - datums
        if missing:
            rejected.add(key)
            questions.append(f"{key}: не подтверждены базы {', '.join(sorted(missing))} в STEP/A02.")

    features = [_as_feature(key, _drawing_entry(shape.candidates[i], groups[key]), request.step_file)
                for key, i in matches.items() if key not in rejected]
    by_id = {f.feature_id: f for f in features}
    for row in rows:
        if error := center_offset_error(row.requirement, by_id):
            questions.append(error)
            rejected.add(row.requirement.feature_id)
    features = [f for f in features if f.feature_id not in rejected]
    # Для элемента STEP без требований технолог должен уточнить обработку и контроль.
    used_keys = set(groups)
    for i, candidate in enumerate(shape.candidates):
        if i in considered or candidate.family not in {"hole", "pocket", "ledge", "counterbore"}:
            continue
        key = f"STEP-{i + 1}"
        while key in used_keys:
            key += "-CAD"
        used_keys.add(key)
        features.append(_as_feature(key, candidate, request.step_file))
        questions.append(f"{key}: найден элемент {candidate.kind} ({candidate.locator}); "
                         "уточните его обозначение и требования в A02.")
    return GeometryOutput(context=request.context, bounds_mm=shape.bounds_mm,
                          features=tuple(features), requirements=tuple(row.requirement for row in rows),
                          unmatched_requirement_ids=tuple(row.requirement.requirement_id for row in rows
                                                          if row.requirement.feature_id in rejected),
                          questions=tuple(questions), requires_engineering_review=bool(questions))
