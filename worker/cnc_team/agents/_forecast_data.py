"""Показания и интервалы отказов, доступные к заданному моменту."""
import csv
from dataclasses import dataclass
from datetime import datetime, timedelta
from io import StringIO
from math import isfinite


MACHINES = ("M01", "M02", "M03")
PHYSICAL = ("spindle_load_pct", "spindle_temp_c", "vibration_rms_mm_s")
WARNING = "warning_count"
HORIZON = timedelta(hours=24)
CADENCE = timedelta(hours=3)


@dataclass(frozen=True)
class Reading:
    machine: str
    time: datetime
    state: str
    operating_hours: float | None
    measurements: tuple[float | None, ...]
    warnings: int | None


@dataclass(frozen=True)
class Failure:
    id: str
    machine: str
    start: datetime
    end: datetime | None

    def active(self, time: datetime) -> bool:
        return self.start <= time and (self.end is None or time < self.end)


def _rows(data: bytes, source: str, required: set[str]) -> csv.DictReader:
    rows = csv.DictReader(StringIO(data.decode("utf-8-sig"), newline=""))
    headers = rows.fieldnames or ()
    if not required.issubset(headers) or len(headers) != len(set(headers)):
        raise ValueError(f"{source}: проверьте заголовки, нужны {', '.join(sorted(required))}.")
    return rows


def parse_time(value: str | None) -> datetime:
    time = datetime.fromisoformat(value or "")
    if time.utcoffset() is None:
        raise ValueError("У временной метки должен быть часовой пояс.")
    return time


def _number(value: str | None) -> float | None:
    if not value or not value.strip():
        return None
    number = float(value)
    if not isfinite(number):
        raise ValueError("Ожидалось конечное число.")
    return number


def read_readings(data: bytes, source: str, as_of: datetime) -> dict[str, list[Reading]]:
    rows = _rows(data, source, {"machine_id", "timestamp", "state", *PHYSICAL})
    by_machine: dict[str, dict[datetime, Reading]] = {machine: {} for machine in MACHINES}
    for row in rows:
        try:
            time = parse_time(row["timestamp"])
            if time > as_of or (machine := row["machine_id"]) not in by_machine:
                continue
            state = row["state"]
            if state not in {"RUN", "IDLE", "FAILURE", "PLANNED_MAINT", "OTHER_STOP"}:
                raise ValueError(f"Неизвестное состояние {state!r}.")
            measurements = tuple(_number(row[name]) for name in PHYSICAL)
            warning_text = (row.get(WARNING) or "").strip()
            warnings = int(warning_text) if warning_text else None
            operating_hours = _number(row.get("operating_hours_h"))
            for value in (measurements[0], measurements[2], warnings, operating_hours):
                if value is not None and value < 0:
                    raise ValueError("Нагрузка, вибрация, предупреждения и наработка неотрицательны.")
            reading = Reading(machine, time, state, operating_hours, measurements, warnings)
            if by_machine[machine].setdefault(time, reading) != reading:
                raise ValueError(f"Для {machine} есть разные показания на один момент.")
        except ValueError as exc:
            raise ValueError(f"{source}, строка {rows.line_num}. {exc}") from exc
    return {name: sorted(items.values(), key=lambda item: item.time)
            for name, items in by_machine.items()}


def latest_reading(history: list[Reading], updates: list[Reading], history_source: str,
                   update_source: str | None) -> tuple[Reading | None, str | None]:
    previous = history[-1] if history else None
    if updates and (previous is None or updates[-1].time >= previous.time):
        last = updates[-1]
        if previous is not None and last.time == previous.time and last != previous:
            raise ValueError(f"{last.machine}: несовместимые показания {history_source} и "
                             f"{update_source} на {last.time.isoformat()}.")
        return last, update_source
    return previous, history_source


def read_failures(data: bytes, source: str, as_of: datetime) -> dict[str, list[Failure]]:
    rows = _rows(data, source, {"event_id", "machine_id", "started_at", "ended_at", "event_type"})
    result: dict[str, list[Failure]] = {machine: [] for machine in MACHINES}
    for row in rows:
        if row["event_type"] != "FAILURE" or (machine := row["machine_id"]) not in result:
            continue
        try:
            start = parse_time(row["started_at"])
            if start > as_of:
                continue
            end = parse_time(row["ended_at"]) if row["ended_at"] else None
            if end is not None and end <= start:
                raise ValueError("Окончание отказа должно быть позже начала.")
            result[machine].append(Failure(row["event_id"], machine, start, end))
        except ValueError as exc:
            raise ValueError(f"{source}, строка {rows.line_num}. {exc}") from exc
    return result
