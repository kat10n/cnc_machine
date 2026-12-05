"""Чтение A02. Координаты привязки в мм отделены от допусков и плана измерения."""
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from math import isfinite
import re

from ..catalogs import read_table
from ..contracts import Requirement, SourceRef
from ..runtime import RunFiles


@dataclass(frozen=True)
class DrawingRow:
    requirement: Requirement
    feature_type: str
    locator: str
    point: tuple[float | None, float | None, float | None]
    note: str = ""


def words(text: str) -> str:
    return " ".join(text.replace("_", " ").casefold().replace("ё", "е").split())


def special_process(*fields: str) -> str | None:
    label = words(" ".join(fields))
    label = re.sub(r"\bбез (?:резьбы|зенковки)\b", "", label)
    match = re.search(r"\b(?:резьб\w*|метчик\w*|зенков\w*|зенкован\w*|"
                      r"[мm]\d+\s*[хx×]\s*\d+(?:[.,]\d+)?)\b", label)
    return match[0] if match else None


def _number(raw: str) -> Decimal:
    number = Decimal(raw.replace(",", "."))
    if not number.is_finite() or not isfinite(float(number)):
        raise ValueError(f"нечисловое значение {raw!r}")
    return number


def _read_row(row: dict[str, str], file_id: str) -> DrawingRow:
    rid = row["requirement_id"]
    parameter = " ".join(row["parameter"].replace("_", " ").split())
    unit = row["unit"] or None
    nominal = row["nominal_or_limit"]
    if not nominal:
        raise ValueError("отсутствует номинал или предел")
    lo, hi = row["lower_deviation"], row["upper_deviation"]
    lower = upper = None
    if unit or lo or hi:
        value = _number(nominal)
        if not unit:
            raise ValueError("у числового требования не указана единица измерения")
        if lo or hi:
            lower = float(value + _number(lo)) if lo else None
            upper = float(value + _number(hi)) if hi else None
        elif "макс" in words(parameter).split():
            upper = float(value)
        elif "мин" in words(parameter).split():
            lower = float(value)
        else:
            raise ValueError("для числового номинала требуется отклонение или признак предела")
        nominal = float(value)
    elif words(parameter) != "обозначение базы":
        try:
            _number(nominal)
        except InvalidOperation:
            pass  # Текстовое требование к поверхности сохраняется дословно.
        else:
            raise ValueError("у числового требования не указана единица измерения")
    req = Requirement(
        requirement_id=rid, feature_id=row["element_id"], parameter=parameter,
        nominal=nominal, lower=lower, upper=upper, unit=unit,
        datum_ids=tuple(base.strip() for base in row["reference_bases"].split("|") if base.strip()),
        instrument_id=row["measurement_id"] or None, source=SourceRef(file_id=file_id, locator=rid),
    )
    point = tuple(float(_number(row[axis])) if row[axis] else None for axis in ("x_mm", "y_mm", "z_mm"))
    return DrawingRow(req, words(row["feature_type"]), words(row["locator"]), point, words(row.get("note", "")))


def read_requirements(files: RunFiles, file_id: str, part_id: str) -> list[DrawingRow]:
    records = read_table(files, file_id, "requirement_id",
                         "part_id element_id feature_type locator x_mm y_mm z_mm "
                         "parameter nominal_or_limit lower_deviation upper_deviation unit "
                         "reference_bases measurement_id")
    if not records:
        raise ValueError(f"{file_id}: таблица требований пуста.")
    rows = []
    for rid, record in records.items():
        if record["part_id"] != part_id:
            raise ValueError(f"{file_id}/{rid}: строка относится к другой детали {record['part_id']}.")
        try:
            rows.append(_read_row(record, file_id))
        except (ValueError, InvalidOperation, OverflowError) as exc:
            raise ValueError(f"{file_id}/{rid}: проверьте поля требования ({exc}).") from exc
    return rows
