"""Подбор ресурсов для одного перехода A05 по строкам справочников выбранного цеха."""
from decimal import Decimal
from math import isclose, isfinite
import re

from ..contracts import Operation, ReviewInput, SourceRef, Transition
from ._operation_checks import _kind, _side


ENGINEER_CODES = frozenset({"INVALID_CATALOG_VALUE", "INVALID_MODE_RANGE", "MISSING_FEATURE_DATA", "NO_MODE"})


class ToolingIssue(ValueError):
    def __init__(self, code: str, message: str, file_id: str, locator: str):
        super().__init__(message)
        self.code = code
        self.message = message
        self.file_id = file_id
        self.locator = locator


def _ids(value: str) -> list[str]:
    return [item.strip() for item in value.split("|") if item.strip()]


def _usable(resource: dict, station: str) -> bool:
    return (station in _ids(resource["machine_ids"]) and
            resource.get("available", "yes").strip().casefold() in {"yes", "true", "1", "да"})


def _mentions(text: str, code: str) -> bool:
    return re.search(r"(?<![\w-])" + re.escape(code) + r"(?![\w-])", text, flags=re.I) is not None


def _positive(value: str, file_id: str, locator: str, field: str) -> float:
    try:
        number = float(value.strip().replace(",", "."))
    except (TypeError, AttributeError, ValueError):
        number = 0.0
    if not isfinite(number) or number <= 0:
        raise ToolingIssue("INVALID_CATALOG_VALUE", f"В поле {field} нужно положительное число.",
                           file_id, locator)
    return number


def _select_fixture(op, row, resources):
    listed = _ids(row["fixture_ids"])
    candidates = [item for item in listed if item in resources
                  and resources[item]["category"] == "Приспособление"
                  and _usable(resources[item], op.workstation_id)]
    # Переход зачистки допускает плиту и тиски. Установ уже согласован в маршруте.
    explicit = {key for key, res in resources.items()
                if res["category"] == "Приспособление" and _mentions(op.setup, key)}
    if explicit:
        candidates = [key for key in candidates if key in explicit]
    fixture_words = (r"\bтиск(?:и|ах|ов|ами|ам)\b",
                     r"\bплит(?:а|ы|е|у|ой|ою|ами|ах|ам)?\b",
                     r"\b(?:лоток|лотк(?:а|у|е|ом|и|ах|ами|ов|ам))\b")
    for pattern in fixture_words:
        if re.search(pattern, op.setup, flags=re.I):
            candidates = [key for key in candidates
                          if re.search(pattern, resources[key]["description"], flags=re.I)]
    if not candidates:
        raise ToolingIssue("NO_FIXTURE",
                           f"Установ и место {op.workstation_id} несовместимы с доступными "
                           f"приспособлениями перехода ({', '.join(listed) or 'пустой список'}).",
                           "A05_03", row["transition_id"])
    return candidates[0]


def _pick_mode(mode, machine, request, tool_id, sources, depth_cap):
    code = mode["cutting_resource_id"]
    if (mode["material"].strip().casefold() != request.job.material.strip().casefold()
            or mode["tool_id"] != tool_id or not _usable(mode, machine["machine_id"])):
        raise ToolingIssue("INCOMPATIBLE_MODE",
                           f"{code} неприменим к сочетанию {request.job.material}, "
                           f"{tool_id}, {machine['machine_id']}.", "A06_02", code)
    sources.append(SourceRef(file_id="A06_02", locator=code))

    def midpoint(low, high, machine_field=None, geometry_cap=None):
        lower = _positive(mode[low], "A06_02", code, low)
        upper = _positive(mode[high], "A06_02", code, high)
        if lower > upper:
            raise ToolingIssue("INVALID_MODE_RANGE", f"У {code} нарушены границы {low} и {high}.",
                               "A06_02", code)
        if machine_field:
            limit = _positive(machine[machine_field], "A05_01", machine["machine_id"], machine_field)
            upper = min(upper, limit)
            if lower > upper:
                raise ToolingIssue("MACHINE_LIMIT", f"{code} требует минимум {lower:g} по {low}, "
                                   f"предел {machine['machine_id']} составляет {limit:g}.",
                                   "A05_01", machine["machine_id"])
        if geometry_cap is not None:
            upper = min(upper, geometry_cap)
            if lower > upper:
                raise ToolingIssue("DEPTH_LIMIT", f"{code}: доступная глубина {upper:g} мм меньше "
                                   f"минимального ap {lower:g} мм.", "A06_02", code)
        return float((Decimal(str(lower)) + Decimal(str(upper))) / 2)

    return dict(mode_id=code,
                spindle_rpm=midpoint("n_min_rpm", "n_max_rpm", "max_spindle_rpm"),
                feed_mm_min=midpoint("feed_min_mm_min", "feed_max_mm_min", "max_feed_mm_min"),
                depth_mm=midpoint("ap_min_mm", "ap_max_mm", geometry_cap=depth_cap) if mode["ap_min_mm"] or mode["ap_max_mm"] else None)


def _vertical_span(feature):
    side = _side(feature.side)
    if side not in {"top", "bottom"} or feature.center_mm is None or feature.depth_mm is None:
        return None
    z = feature.center_mm[2]
    return (z - feature.depth_mm, z) if side == "top" else (z, z + feature.depth_mm)


def _drill_span(hole, features, sources):
    # Сквозной канал сверлится до цекования. Добавляем к малому цилиндру
    # только смежные соосные ступени на этой же детали.
    span = _vertical_span(hole)
    if not hole.through or span is None:
        return None
    low, high = span
    for step in features.values():
        if (_kind(step) != "counterbore" or step.diameter_mm is None or hole.diameter_mm is None
                or step.diameter_mm <= hole.diameter_mm or (ends := _vertical_span(step)) is None):
            continue
        if (any(abs(a - b) > 1e-6 for a, b in zip(step.center_mm[:2], hole.center_mm[:2]))
                or ends[1] < low - 1e-6 or ends[0] > high + 1e-6):
            continue
        low, high = min(low, ends[0]), max(high, ends[1])
        sources.append(step.source)
    return (low, high) if (low, high) != span else None


def _geometry_notes(op, row, tool, request, sources):
    action = row["action"].casefold()
    drill = tool["description"].casefold().startswith("сверло")
    ream = "развертк" in tool["description"].casefold().replace("ё", "е")
    axial = drill or ream
    pilot = drill and "под разв" in action
    pocket = "карман" in action
    bore = "ступень" in action
    if ("просверл" in action and not drill) or ("развернуть" in action and not ream):
        raise ToolingIssue("WRONG_TOOL_TYPE", f"{tool['resource_id']} не выполняет действие «{row['action']}».",
                           "A05_03", row["transition_id"])
    diameter = _positive(tool["diameter_mm"], "A06_01", tool["resource_id"], "diameter_mm")
    length = _positive(tool["work_length_mm"], "A06_01", tool["resource_id"], "work_length_mm")
    features = {f.feature_id: f for f in request.geometry.features}
    notes, reference_axes = [], []
    depth_cap = length
    for fid in op.feature_ids:
        f = features[fid]
        if bore and f.through and _kind(f) == "hole":
            reference_axes.append(fid)
            sources.append(f.source)
            continue
        invalid = None
        depth = f.depth_mm
        entry = f.center_mm
        if axial:
            if f.diameter_mm is None:
                raise ToolingIssue("MISSING_FEATURE_DATA", f"{fid}: геометрия не задаёт диаметр отверстия.",
                                   f.source.file_id, f.source.locator)
            if pilot and diameter >= f.diameter_mm:
                invalid = "не остаётся положительного припуска для развёртывания"
            elif not pilot and not isclose(diameter, f.diameter_mm, abs_tol=1e-6):
                invalid = f"номинал отверстия Ø{f.diameter_mm:g} не совпадает с Ø{diameter:g} инструмента"
            elif "сквозн" in action and f.through is not True:
                invalid = "переход предназначен для сквозного отверстия"
            if span := _drill_span(f, features, sources):
                depth = span[1] - span[0]
                entry = (*f.center_mm[:2], span[1] if _side(f.side) == "top" else span[0])
            if depth is None and f.through and f.axis:
                # Для оси, параллельной координатной, габарит ограничивает глубину сверху.
                for i, component in enumerate(f.axis):
                    if isclose(abs(component), 1.0) and all(isclose(v, 0, abs_tol=1e-8)
                                                           for j, v in enumerate(f.axis) if j != i):
                        depth = request.geometry.bounds_mm[i]
                        break
            if depth is None:
                raise ToolingIssue("MISSING_FEATURE_DATA", f"{fid}: неизвестна глубина для проверки рабочей длины.",
                                   f.source.file_id, f.source.locator)
        elif pocket:
            if not f.dimensions_mm or len(f.dimensions_mm) < 2 or depth is None:
                raise ToolingIssue("MISSING_FEATURE_DATA", f"{fid}: не подтверждены раскрытие и глубина кармана.",
                                   f.source.file_id, f.source.locator)
            elif diameter > min(f.dimensions_mm[:2]):
                invalid = "фреза шире раскрытия кармана"
            limits = []
            for rq in request.geometry.requirements:
                if rq.feature_id == fid and "радиус" in rq.parameter.casefold() and rq.unit in {"mm", "мм"}:
                    sources.append(rq.source)
                    radius = rq.upper if rq.upper is not None else rq.nominal
                    if isinstance(radius, (float, int)):
                        limits.append(radius)
            # Если A02 не задаёт допуск скругления, проверяем наименьший
            # внутренний угол номинального профиля STEP, включая острый угол.
            radius = min(limits, default=f.min_corner_radius_mm)
            if radius is None and not invalid:
                raise ToolingIssue("MISSING_FEATURE_DATA", f"{fid}: уточните внутренние радиусы кармана.",
                                   f.source.file_id, f.source.locator)
            if not invalid and radius is not None and diameter / 2 > radius + 1e-6:
                invalid = f"радиус фрезы {diameter / 2:g} мм превышает допустимый радиус угла {radius:g} мм"
        elif bore:
            if f.diameter_mm is None or depth is None:
                raise ToolingIssue("MISSING_FEATURE_DATA", f"{fid}: нужны диаметр и глубина цилиндрической ступени.",
                                   f.source.file_id, f.source.locator)
            if diameter >= f.diameter_mm:
                invalid = "для круговой интерполяции диаметр фрезы должен быть меньше диаметра ступени"
        if "внешний контур" in action and f.dimensions_mm and len(f.dimensions_mm) == 3:
            depth = f.dimensions_mm[2]
        if depth is not None and (length < depth or (axial and f.through and length <= depth)):
            invalid = f"рабочая длина {length:g} мм недостаточна для глубины {depth:g} мм"
        if invalid:
            raise ToolingIssue("TOOL_GEOMETRY", f"{fid}, {tool['resource_id']}: {invalid}.",
                               f.source.file_id, f.source.locator)
        sources.append(f.source)
        detail = fid
        if axial:
            detail += (f", сверлить Ø{diameter:g} мм под Ø{f.diameter_mm:g} мм" if pilot
                       else f" Ø{diameter:g} мм")
            if entry is not None:
                x, y, z = entry
                detail += f" (X {x:g}, Y {y:g}, Z {z:g} мм)"
            if pilot:
                detail += f", припуск на диаметр {f.diameter_mm - diameter:g} мм"
        elif bore:
            detail += f" Ø{f.diameter_mm:g} мм ({f.side})"
        elif f.dimensions_mm:
            detail += " " + " × ".join(f"{v:g}" for v in f.dimensions_mm) + " мм"
        if f.depth_mm is not None or axial and depth is not None:
            detail += f", глубина {depth:g} мм"
            depth_cap = min(depth_cap, depth)
        notes.append(detail)
    if (axial or pocket or bore) and not notes:
        raise ToolingIssue("MISSING_TARGET", "Выбранному переходу не назначен элемент детали.",
                           "A05_03", row["transition_id"])
    description = ("Элементы операции — " + ". ".join(notes)) if notes else ""
    if reference_axes:
        description += ". Привязка к оси " + ", ".join(reference_axes)
    return description, depth_cap


def select_transition(op: Operation, row: dict, machine: dict, resources: dict,
                      modes: dict, request: ReviewInput) -> Transition:
    """Строит переход из выданных соответствий; при конфликте возвращает адрес исходной строки."""
    step = row["transition_id"]
    if row["operation_id"] != op.operation_code:
        raise ToolingIssue("WRONG_TRANSITION", f"{step} относится к другой операции.", "A05_03", step)
    fixture = _select_fixture(op, row, resources)
    sources = [SourceRef(file_id=file_id, locator=key) for file_id, key in
               (("A05_02", op.operation_code), ("A05_03", step),
                ("A05_01", op.workstation_id), ("A06_01", fixture))]
    tool_id, mode_id = row["tool_id"], row["cutting_resource_id"]
    holder_id = None
    values = {}
    description = row["action"].rstrip(".")
    if not description or (not tool_id and re.search(
            r"обработать|обработк[ау]|просверлить|развернуть|фрезеровать|снять заусенцы",
            description.casefold().replace("ё", "е"))):
        raise ToolingIssue("INVALID_CATALOG_VALUE", f"В {step} проверьте описание действия и назначение инструмента.",
                           "A05_03", step)
    if tool_id:
        tool = resources.get(tool_id)
        if (not tool or tool["category"] not in {"Режущий инструмент", "Ручной инструмент"}
                or not _usable(tool, op.workstation_id)):
            raise ToolingIssue("NO_TOOL", f"{tool_id} отсутствует или недоступен на {op.workstation_id}.",
                               "A06_01", tool_id)
        sources.append(SourceRef(file_id="A06_01", locator=tool_id))
        if tool["category"] == "Режущий инструмент":
            if mode_id not in modes:
                raise ToolingIssue("NO_MODE", f"Для {step} отсутствует строка режима {mode_id}.",
                                   "A05_03", step)
            holders = sorted(key for key, item in resources.items()
                             if item["category"] == "Вспомогательный инструмент"
                             and _mentions(item["note"], tool_id) and _usable(item, op.workstation_id))
            if not holders:
                raise ToolingIssue("NO_HOLDER", f"Нет подходящего держателя для {tool_id} на {op.workstation_id}.",
                                   "A06_01", tool_id)
            holder_id = holders[0]
            sources.append(SourceRef(file_id="A06_01", locator=holder_id))
            detail, depth_cap = _geometry_notes(op, row, tool, request, sources)
            values = _pick_mode(modes[mode_id], machine, request, tool_id, sources, depth_cap)
            # Некоторые учебные строки A05 содержат обозначения элементов конкретного
            # чертежа. Обрабатываемые элементы и опорную ось указывает detail из STEP.
            action = description.casefold()
            kinds = {_kind(f) for f in request.geometry.features if f.feature_id in op.feature_ids}
            if kinds == {"ledge"} and "уступ" in action:
                description = "Обработать плоскость и стенку уступа"
            elif "counterbore" in kinds and "ступень" in action:
                description = "Обработать цилиндрическую ступень"
            description = ". ".join(item for item in (description, detail) if item)
    if mode_id and not values:
        raise ToolingIssue("UNEXPECTED_MODE", f"Режим {mode_id} не связан с режущим инструментом.",
                           "A05_03", step)
    return Transition(operation_number=op.number, transition_code=step, description=description + ".",
                      setup=op.setup, tool_id=tool_id or None, holder_id=holder_id, fixture_id=fixture,
                      sources=list(dict.fromkeys(sources)), **values)
