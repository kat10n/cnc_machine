"""Построение переходов между видами обработки для семейства призматических деталей."""
from collections import defaultdict
from dataclasses import dataclass
from math import hypot, isclose, isfinite
import re
from typing import Literal

from ..contracts import Feature, Issue, RouteInput, SourceRef
from ._operation_checks import _SIDE_AXIS, _ids, _kind, _role, _side


@dataclass(frozen=True)
class PlanStep:
    code: str
    feature_ids: tuple[str, ...]
    setup: str
    rationale: str
    sources: tuple[SourceRef, ...]


class PlanProblem(ValueError):
    def __init__(self, status: Literal["blocked", "needs_engineer"], issue: Issue):
        super().__init__(issue.message)
        self.status = status
        self.issue = issue


def _stop(code, message, source, status="needs_engineer"):
    raise PlanProblem(status, Issue(code=code, message=message, source=source))


def _single(codes, role, source):
    if len(codes) == 1:
        return codes[0]
    if not codes:
        _stop("NO_PROCESS", f"Для задачи «{role}» в A05 отсутствует подходящий способ обработки.",
              source, "blocked")
    _stop("AMBIGUOUS_PROCESS", f"Для задачи «{role}» применимы несколько операций: {', '.join(codes)}. "
          "Технологу нужно подтвердить выбор.", source)


def _access(feature):
    side = _side(feature.side)
    if not side:
        _stop("UNKNOWN_ACCESS", f"Уточните сторону доступа к элементу {feature.feature_id}.", feature.source)
    return side


def _axial_tools(code, operations, transitions, resources):
    tools = []
    for tid in _ids(operations[code]["transition_ids"]):
        row = transitions.get(tid)
        if not row or row["operation_id"] != code:
            _stop("CATALOG_DATA", f"Проверьте связь {code} с переходом {tid}.", SourceRef(file_id="A05_03", locator=tid))
        tool_id = row["tool_id"]
        if not tool_id:
            continue
        tool = resources.get(tool_id)
        if not tool:
            _stop("CATALOG_DATA", f"В A06 отсутствует инструмент {tool_id} для {tid}.",
                  SourceRef(file_id="A05_03", locator=tid))
        try:
            diameter = float(tool["diameter_mm"].replace(",", "."))
            if not isfinite(diameter) or diameter <= 0:
                raise ValueError
        except (KeyError, ValueError):
            _stop("CATALOG_DATA", f"Проверьте диаметр инструмента {tool_id}.",
                  SourceRef(file_id="A06_01", locator=tool_id))
        tools.append((diameter, row))
    return tools


def _entry_supported(feature, operation, transition):
    if feature.through:
        return True
    # Выход сверла/заходной конус развёртки у глухого дна требуют отдельного
    # подтверждения метода. В семействе A05 встречаются сквозные переходы.
    text = " ".join((operation["operation_name"], operation["note"], transition["action"])).casefold()
    return "глух" in text and "только сквозн" not in text


def _hole_process(feature, reqs, roles, operations, transitions, resources):
    diameter = feature.diameter_mm
    side = _access(feature)
    if not diameter or feature.through is None or feature.center_mm is None or feature.axis is None:
        _stop("INCOMPLETE_HOLE", f"Для {feature.feature_id} подтвердите диаметр, ось, центр и сквозность.", feature.source)
    surface_reqs = [r for r in reqs if r.parameter.casefold().startswith("ra")]
    finish = bool(surface_reqs)
    diam_reqs = [r for r in reqs if r.parameter.casefold().strip() == "диаметр"]
    instruments = {r.instrument_id for r in (*diam_reqs, *surface_reqs) if r.instrument_id}
    candidates = defaultdict(list)
    evidence = []
    for role in ("drill", "ream"):
        for code in roles[role]:
            op = operations[code]
            if (op_side := _side(op["operation_name"] + " " + op["note"])) and op_side != side:
                continue
            if instruments - set(_ids(op["measurement_ids"])):
                continue
            for size, transition in _axial_tools(code, operations, transitions, resources):
                if not isclose(size, diameter, rel_tol=0, abs_tol=1e-6):
                    continue
                if not _entry_supported(feature, op, transition):
                    continue
                if finish and "ra" not in op["control"].casefold():
                    continue
                candidates[role].append(code)
                evidence.extend([SourceRef(file_id="A05_03", locator=transition["transition_id"]),
                                 SourceRef(file_id="A06_01", locator=transition["tool_id"])])
    method = "drill" if candidates["drill"] and not finish else "ream"
    if not candidates[method] and candidates["drill"]:
        method = "drill"
    hole_kind = "сквозное" if feature.through else "глухое"
    code = _single(list(dict.fromkeys(candidates[method])),
                   f"{feature.feature_id}, {hole_kind} отверстие Ø{diameter:g} мм", feature.source)
    if method == "drill":
        return (code,), evidence
    ref = SourceRef(file_id="A05_02", locator=code)
    required = re.search(r"после\s+(OP\d+)\b", operations[code]["note"], re.I)
    pilots = [required[1].upper()] if required else roles["predrill"]
    compatible = []
    for pilot in pilots:
        if pilot not in roles["predrill"]:
            continue
        row = operations[pilot]
        if (pilot_side := _side(row["operation_name"] + " " + row["note"])) and pilot_side != side:
            continue
        for size, transition in _axial_tools(pilot, operations, transitions, resources):
            if size < diameter and _entry_supported(feature, row, transition):
                compatible.append(pilot)
                evidence += [SourceRef(file_id="A05_03", locator=transition["transition_id"]),
                             SourceRef(file_id="A06_01", locator=transition["tool_id"])]
    return (_single(list(dict.fromkeys(compatible)), f"подготовка под {code}", ref), code), evidence


def plan_steps(request: RouteInput, operations: dict, transitions: dict, resources: dict) -> list[PlanStep]:
    """Назначить способы и установы. Рабочие места и перемещения выбираются отдельно."""
    geom = request.geometry
    if geom.requires_engineering_review:
        _stop("GEOMETRY_CONFLICT", " ".join(geom.questions), SourceRef(file_id="A01", locator="Сверка STEP с A02"))
    if geom.unmatched_requirement_ids or not geom.features or not geom.requirements:
        _stop("INCOMPLETE_GEOMETRY", "До построения маршрута свяжите требования A02 с элементами STEP.",
              SourceRef(file_id="A02", locator=", ".join(geom.unmatched_requirement_ids) or "перечень требований"))
    roles, kinds, requirements = defaultdict(list), defaultdict(list), defaultdict(list)
    for code, row in operations.items():
        roles[_role(row)].append(code)
    for f in geom.features:
        kind = _kind(f)
        if kind == "unknown":
            _stop("UNKNOWN_FEATURE_KIND", f"Уточните способ изготовления {f.feature_id} («{f.kind}»).", f.source)
        kinds[kind].append(f)
    for rq in geom.requirements:
        requirements[rq.feature_id].append(rq)

    steps = []
    rules = {r.rule_id: r.source for r in request.rules.rules}

    def append(code, features, setup, reason, refs=()):
        sources = [SourceRef(file_id=request.operations_file, locator=code), *refs]
        if "N06" in rules:
            sources.append(rules["N06"])
        if _role(operations[code]) == "inspect" and "U04" in rules:
            sources.append(rules["U04"])
        sources.extend(f.source for f in features)
        sources.extend(rq.source for f in features for rq in requirements[f.feature_id])
        steps.append(PlanStep(code, tuple(f.feature_id for f in features), setup, reason,
                              tuple(dict.fromkeys(sources))))

    def by_role(role, features, setup, reason):
        code = _single(roles[role], role, features[0].source)
        append(code, features, setup, reason)

    def milling_method(role, feature, side):
        applicable = []
        for code in roles[role]:
            row = operations[code]
            descriptions = [row["operation_name"], row["note"]]
            descriptions.extend(transitions[tid]["action"] for tid in _ids(row["transition_ids"]) if tid in transitions)
            directions = {_side(text) for text in descriptions} - {None}
            if directions == {side} or (not directions and role != "counterbore"):
                applicable.append(code)
        return _single(applicable, f"{feature.feature_id}, {feature.kind}, {feature.side}", feature.source)

    body = kinds["body"]
    faces, lateral = [], []
    for plane in kinds["plane"]:
        if _side(plane.side) in {"top", "bottom"}:
            faces.append(plane)
        elif any(s in plane.side.casefold() for s in ("боков", "side", "lateral")):
            lateral.append(plane)
        else:
            _stop("UNKNOWN_DATUM_SIDE", f"Уточните ориентацию базовой плоскости {plane.feature_id}.", plane.source)
    stock, bounds = request.job.stock_mm, geom.bounds_mm
    if any(s < b - 1e-6 for s, b in zip(stock, bounds, strict=True)):
        _stop("STOCK_TOO_SMALL", "Габариты заготовки по XYZ меньше размеров детали. Проверьте ориентацию.", request.job.source)
    if request.context.purpose == "case" and not body and (
            (not faces and stock[2] > bounds[2] + 1e-6) or
            (not lateral and any(stock[i] > bounds[i] + 1e-6 for i in (0, 1)))):
        _stop("INCOMPLETE_GEOMETRY", "Для снятия припуска укажите наружный контур и базовые плоскости.",
              request.job.source)
    if faces or (body and stock[2] > bounds[2] + 1e-6):
        by_role("face", faces + body, "Зажать заготовку в тисках на параллельных подкладках. "
                "После обработки первой базы перевернуть и опереть деталь обработанной плоскостью.",
                "Получить опорную плоскость и выдержать толщину перед последующими установами.")
    if lateral or (body and any(stock[i] > bounds[i] + 1e-6 for i in (0, 1))):
        by_role("contour", lateral + body, "Опереть на обработанную плоскость. На плите обеспечить "
                "доступ по контуру последовательной перестановкой прижимов.",
                "Получить боковые базы для координат элементов.")
    for role, label in (("ledge", "уступ"), ("pocket", "карман")):
        for f in kinds[role]:
            side = _access(f)
            code = milling_method(role, f, side)
            approach = "сверху" if side == "top" else "снизу после переустанова"
            append(code, [f], f"Опереть деталь на базовую плоскость, ориентировать по боковым базам. Подвод {approach}.",
                   f"Обработать {label} с привязкой к готовым базам.")

    families = defaultdict(list)
    evidence = defaultdict(list)
    for hole in kinds["hole"]:
        sequence, refs = _hole_process(hole, requirements[hole.feature_id], roles, operations, transitions, resources)
        key = sequence, _access(hole)
        families[key].append(hole)
        evidence[key].extend(refs)
    for (sequence, side), holes in sorted(families.items(), key=lambda item: (len(item[0][0]), item[0])):
        if side in _SIDE_AXIS:
            face = side[0].upper() + side[1:]
            setup = (f"Переустановить деталь на 90° и закрепить на опорах с упорами. "
                     f"Восстановить базы, совместить ось {face[0]} со шпинделем. Подвод со стороны {face}.")
        else:
            direction = "сверху" if side == "top" else "снизу после переустанова"
            setup = f"Опереть на плоскость и установить по боковым базам. Подвести инструмент {direction}."
        if any(f.through for f in holes):
            setup += " Обеспечить свободный выход инструмента."
        refs = evidence[sequence, side]
        for code in sequence:
            role = _role(operations[code])
            reason = {"drill": "Диаметр инструмента соответствует номиналу отверстия.",
                      "predrill": "Оставить припуск на последующее развёртывание по той же оси.",
                      "ream": "Довести подготовленное отверстие до заданного диаметра и качества поверхности."}[role]
            append(code, holes, setup, reason, refs)

    stepped_holes = set()
    for step in kinds["counterbore"]:
        side = _access(step)
        if side not in {"top", "bottom"}:
            _stop("UNKNOWN_ACCESS", f"Уточните боковой установ для ступени {step.feature_id}.", step.source)
        axes = [hole for hole in kinds["hole"] if hole.through and _access(hole) in {"top", "bottom"}
                and hole.center_mm and step.center_mm
                and hypot(hole.center_mm[0] - step.center_mm[0], hole.center_mm[1] - step.center_mm[1]) <= 1e-6]
        if len(axes) != 1:
            _stop("AMBIGUOUS_AXIS", f"Для {step.feature_id} требуется одна подтверждённая ось сквозного отверстия.", step.source)
        hole = axes[0]
        if hole.feature_id in stepped_holes:
            _stop("MULTISTAGE_BORE", f"Для нескольких ступеней отверстия {hole.feature_id} "
                  "подтвердите порядок обработки и длину хода инструмента.", step.source)
        stepped_holes.add(hole.feature_id)
        code = milling_method("counterbore", step, side)
        setup = ("Перевернуть и закрепить деталь с доступом снизу." if side == "bottom"
                 else "Закрепить деталь с доступом сверху.")
        append(code, [step, hole], setup + " Восстановить базы и совместить ось ступени с обработанным отверстием.",
               "После сверления обработать цилиндрическую ступень по общей оси.")
    if not steps:
        _stop("NO_CUTTING_FEATURES", "По геометрии и припускам не определена операция обработки.",
              geom.features[0].source)
    by_role("deburr", list(geom.features), "Закрепить деталь на плите, переустановить для доступа к выходным кромкам.",
            "Удалить заусенцы перед окончательным контролем.")
    by_role("inspect", list(geom.features), "Базировать на контрольном столе по опорной и боковым плоскостям. "
            "Переустановить для доступа к противоположной стороне.",
            "Проверить размеры и состояние поверхностей по A02.")
    return steps
