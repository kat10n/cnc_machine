"""Привязка карты эскизов к согласованной операции и требованиям A02."""
from dataclasses import dataclass, field
from decimal import Decimal

from ..contracts import ExportInput, Feature, Operation, Requirement, Transition
from ._geometry_requirements import words


@dataclass(frozen=True)
class SketchDimension:
    requirement: Requirement
    role: str
    label: str
    value: str


@dataclass(frozen=True)
class SketchPlan:
    part_id: str
    revision: str
    operation: Operation
    operation_name: str
    transitions: tuple[Transition, ...]
    features: tuple[Feature, ...]
    dimensions: tuple[SketchDimension, ...]
    surface_description: str
    datums: tuple[Feature, ...] = ()
    future_holes: tuple[Feature, ...] = ()
    datum_labels: dict[str, str] = field(default_factory=dict)
    surface_locations: dict[str, str] = field(default_factory=dict)


_OPERATION_SURFACES = {
    "OP10": "Базовая и противоположная плоскости детали",
    "OP20": "Обрабатываемые боковые поверхности наружного контура",
    "OP25": "Дно и вертикальная стенка уступа",
    "OP30": "Дно и стенки кармана после чистовой обработки",
    "OP40": "Цилиндрические стенки просверленных отверстий",
    "OP60": "Цилиндрическая стенка отверстия после развёртывания",
    "OP70": "Цилиндрическая стенка и кольцевой уступ ступени",
}
_DEFAULT_CODES = ("OP30", "OP60")

_DIMENSION_LABELS = {
    "diameter": "Диаметр",
    "radius": "Радиус скруглений",
    "width": "Ширина",
    "length": "Длина",
    "depth": "Глубина",
    "x": "Положение по X",
    "y": "Положение по Y",
    "z": "Толщина",
    "roughness": "Шероховатость Ra",
    "flatness": "Плоскостность",
}
_ROLE_ORDER = tuple(_DIMENSION_LABELS)


def select_operations(request: ExportInput, operation_numbers: tuple[str, ...] | None = None) -> tuple[Operation, ...]:
    """По умолчанию выбирает карман и развёртывание по типу из текущей МК."""
    operations = request.route.operations
    if operation_numbers is None:
        selected = [next((op for op in operations if op.operation_code == code), None)
                    for code in _DEFAULT_CODES]
        return tuple(op for op in selected if op is not None)

    by_number = {op.number: op for op in operations}
    selected = []
    for number in dict.fromkeys(operation_numbers):
        operation = by_number.get(number)
        if operation is None:
            raise ValueError(f"Операция {number} отсутствует в МК текущего запуска.")
        if operation.operation_code not in _OPERATION_SURFACES:
            raise ValueError(f"Построение для операции {number} ({operation.operation_code}) "
                             "не поддерживается по геометрии готовой детали.")
        selected.append(operation)
    return tuple(selected)


def _role(parameter: str) -> str:
    name = words(parameter)
    if "диаметр" in name:
        return "diameter"
    if "радиус" in name:
        return "radius"
    if "ширина" in name or name == "габарит x":
        return "width"
    if "длина" in name or name == "габарит y":
        return "length"
    if "глубина" in name:
        return "depth"
    if name.startswith("x "):
        return "x"
    if name.startswith("y "):
        return "y"
    if "толщина" in name or name == "габарит z":
        return "z"
    if name.startswith("ra") or "шероховатость" in name:
        return "roughness"
    if "плоскостность" in name:
        return "flatness"
    return "other"


def _decimal(value: Decimal) -> str:
    return format(value.normalize() if value else Decimal(0), "f").replace(".", ",")


def _signed(value: Decimal) -> str:
    return ("+" if value > 0 else "") + _decimal(value)


def _dimension(requirement: Requirement) -> SketchDimension:
    role = _role(requirement.parameter)
    nominal = Decimal(str(requirement.nominal))
    lower = Decimal(str(requirement.lower)) if requirement.lower is not None else None
    upper = Decimal(str(requirement.upper)) if requirement.upper is not None else None
    unit = "" if requirement.unit in ("mm", "мм") else f" {requirement.unit or ''}".rstrip()
    if requirement.unit in ("um", "µm", "μm", "мкм"):
        unit = " мкм"
    prefix = {"diameter": "Ø", "radius": "R"}.get(role, "")
    parameter = words(requirement.parameter).split()
    value = f"{prefix}{_decimal(nominal)}"
    if "макс" in parameter and upper is not None:
        value = f"≤{prefix}{_decimal(upper)}"
    elif "мин" in parameter and lower is not None:
        value = f"≥{prefix}{_decimal(lower)}"
    elif lower is not None and upper is not None:
        down, up = lower - nominal, upper - nominal
        deviation = f"±{_decimal(up)}" if up == -down and up > 0 else f"{_signed(up)}/{_signed(down)}"
        value += f" {deviation}"
    elif lower is not None:
        value += f" (ниж. откл. {_signed(lower - nominal)})"
    elif upper is not None:
        value += f" (верх. откл. {_signed(upper - nominal)})"
    return SketchDimension(requirement, role, _DIMENSION_LABELS.get(role, requirement.parameter), value + unit)


def _applies(code: str, requirement: Requirement) -> bool:
    role = _role(requirement.parameter)
    if code == "OP10":
        return role in {"z", "roughness", "flatness"}
    if code == "OP20":
        return role in {"width", "length", "roughness", "flatness", "other"}
    return True


def build_plan(request: ExportInput, operation: Operation, operation_name: str, *,
               axis_labels: tuple[str, str] | None = None, surface_locations: dict[str, str] | None = None) -> SketchPlan:
    if operation.operation_code not in _OPERATION_SURFACES:
        raise ValueError(f"Оформление операции {operation.number} не поддерживается.")
    if operation not in request.route.operations:
        raise ValueError(f"Операция {operation.number} не относится к текущей МК.")
    transitions = tuple(step for step in request.review.transitions if step.operation_number == operation.number)
    if not transitions:
        raise ValueError(f"Для операции {operation.number} нет согласованных переходов.")

    by_id = {feature.feature_id: feature for feature in request.geometry.features}
    features = tuple(by_id[key] for key in operation.feature_ids)
    if operation.operation_code == "OP70":
        # Сквозное отверстие в ОК используется для совмещения осей. Оно уже
        # изготовлено и остаётся на виде только как контекст для ступени.
        features = tuple(feature for feature in features if feature.through is False)
    matching = {feature.feature_id for feature in features}
    dimensions = [_dimension(requirement) for requirement in request.geometry.requirements
                  if requirement.feature_id in matching and isinstance(requirement.nominal, (int, float))
                  and requirement.source.file_id == "A02" and _applies(operation.operation_code, requirement)]
    if not any(dim.requirement.unit in ("mm", "мм")
               and (dim.requirement.lower is not None or dim.requirement.upper is not None)
               and dim.role not in {"roughness", "flatness"} for dim in dimensions):
        raise ValueError(f"Для операции {operation.number} в A02 нет размеров с предельными значениями.")
    positions = {key: index for index, key in enumerate(operation.feature_ids)}
    order = {role: index for index, role in enumerate(_ROLE_ORDER)}
    dimensions.sort(key=lambda d: (positions[d.requirement.feature_id], order.get(d.role, len(order))))
    datum_ids = {datum for d in dimensions for datum in d.requirement.datum_ids}
    datums = tuple(by_id[key] for key in sorted(datum_ids) if key in by_id)
    labels = {}
    for datum in datums:
        if axis_labels and datum.axis:
            for i, label in enumerate(axis_labels):
                if abs(datum.axis[i]) > .999 and any(
                    d.role == ("x", "y")[i] and d.requirement.datum_ids == (datum.feature_id,) for d in dimensions
                ):
                    labels[datum.feature_id] = label
    operations = request.route.operations
    index = operations.index(operation)
    existing = {key for op in operations[:index+1] for key in op.feature_ids}
    drilled_later = {key for op in operations[index+1:] if op.operation_code in {"OP40", "OP50"} for key in op.feature_ids}
    future = tuple(f for f in by_id.values() if f.feature_id in drilled_later - existing and
                   f.kind == "Сквозное отверстие" and f.through and f.diameter_mm and f.depth_mm)
    return SketchPlan(request.context.part_id, request.context.revision, operation, operation_name,
                      transitions, features, tuple(dimensions), _OPERATION_SURFACES[operation.operation_code],
                      datums, future, labels, surface_locations or {})
