"""Прогноз нового отказа на 24 часа по учебным таблицам A08/A09."""
import csv
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np


CUTOFF = datetime.fromisoformat("2026-11-19T00:00:00+03:00")
AS_OF = datetime.fromisoformat("2026-11-28T09:00:00+03:00")
HORIZON = timedelta(hours=24)
FEATURES = ("spindle_load_pct", "spindle_temp_c", "vibration_rms_mm_s", "warning_count")
MACHINES = ("M01", "M02", "M03")
ALERT = 0.5


def read_table(folder, prefix):
    matches = list(folder.rglob(prefix + "_*.csv"))
    if len(matches) != 1:
        raise ValueError(f"Выберите один комплект участника. Таблиц {prefix} найдено: {len(matches)}.")
    with matches[0].open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def default_folder():
    project = Path(__file__).resolve().parents[1]
    for folder in sorted(project.glob("Модели-*/Модели/*_Komanda_*")):
        if folder.is_dir() and (folder / "TZ_uchastnika.docx").is_file():
            return folder
    raise ValueError("Укажите распакованную папку одной команды через --data.")


@dataclass
class Model:
    mean: np.ndarray
    scale: np.ndarray
    weights: np.ndarray

    def predict(self, x):
        z = (np.asarray(x) - self.mean) / self.scale
        return sigmoid(z @ self.weights[1:] + self.weights[0])


def sigmoid(x):
    return 1 / (1 + np.exp(-np.clip(x, -500, 500)))


def train(x, y):
    x, y = np.asarray(x), np.asarray(y)
    if len(np.unique(y)) != 2:
        raise ValueError("Для обучения нужны примеры обоих классов.")
    mean, scale = x.mean(axis=0), x.std(axis=0)
    scale[scale == 0] = 1
    design = np.column_stack((np.ones(len(x)), (x - mean) / scale))
    weights = np.zeros(design.shape[1])
    # Логистическая регрессия с L2, C=1. Свободный член не штрафуется.
    penalty = np.diag([0.] + [1.] * x.shape[1])
    for _ in range(100):
        probs = sigmoid(design @ weights)
        grad = design.T @ (probs - y) + penalty @ weights
        curvature = probs * (1 - probs)
        hessian = (design.T * curvature) @ design + penalty
        step = np.linalg.solve(hessian, grad)
        weights -= step
        if np.max(np.abs(step)) < 1e-9:
            return Model(mean, scale, weights)
    raise ValueError("Не удалось завершить обучение модели.")


@dataclass
class Workshop:
    machines: dict
    operations: dict
    snapshots: dict
    model: Model
    metrics: dict
    as_of: datetime


def load_workshop(folder, as_of=AS_OF):
    if as_of.tzinfo is None or as_of < CUTOFF:
        raise ValueError("Нужен момент после границы обучения с указанием часового пояса.")
    equipment = {r["machine_id"]: r for r in read_table(folder, "!A05_01")}
    operations = {r["operation_id"]: r for r in read_table(folder, "!A05_02")
                  if set(r["machine_ids"].split("|")).intersection(MACHINES)}
    events = {m: [] for m in MACHINES}
    for row in read_table(folder, "!A09"):
        start = datetime.fromisoformat(row["started_at"])
        if row["event_type"] == "FAILURE" and start <= as_of:
            end = datetime.fromisoformat(row["ended_at"]) if row["ended_at"] else None
            events[row["machine_id"]].append((start, end))

    inputs, labels, valid_x, valid_y = [], [], [], []
    snapshots = {}
    for row in read_table(folder, "!A08"):
        t = datetime.fromisoformat(row["timestamp"])
        if t > as_of:
            continue
        machine = row["machine_id"]
        values = tuple(float(row[name]) for name in FEATURES)
        if not np.isfinite(values).all():
            raise ValueError(f"Пропуск показания {machine} на {t.isoformat()}.")
        if t >= CUTOFF:
            group = snapshots.setdefault(t, {})
            if machine in group:
                raise ValueError(f"Дубликат показания {machine} на {t.isoformat()}.")
            group[machine] = (row["state"], values)
        end_window = t + HORIZON
        if end_window > as_of:
            continue
        failures = events[machine]
        if any(start <= t and (end is None or t < end) for start, end in failures):
            continue
        target = int(any(t < start <= end_window for start, _ in failures))
        if end_window < CUTOFF:
            inputs.append(values)
            labels.append(target)
        elif t >= CUTOFF:
            valid_x.append(values)
            valid_y.append(target)

    if as_of not in snapshots or set(snapshots[as_of]) != set(MACHINES):
        raise ValueError("На выбранный момент нет полного среза A08 для трёх станков.")
    model = train(inputs, labels)
    actual = np.array(valid_y, dtype=bool)
    predicted = model.predict(valid_x) >= ALERT if len(actual) else np.array([], dtype=bool)
    metrics = dict(train=len(labels), train_pos=sum(labels), valid=len(actual),
                   tp=int(sum(predicted & actual)), fp=int(sum(predicted & ~actual)),
                   fn=int(sum(~predicted & actual)), tn=int(sum(~predicted & ~actual)))
    return Workshop(equipment, operations, snapshots, model, metrics, as_of)


def assess(workshop, operation, moment, disabled=()):
    op = workshop.operations[operation]
    result = []
    for machine in MACHINES:
        equip = workshop.machines[machine]
        obs = workshop.snapshots[moment].get(machine)
        state, values = obs if obs else (None, None)
        risk = None if not obs or state == "FAILURE" else float(workshop.model.predict(values))
        if operation not in equip["operation_ids"].split("|") or machine not in op["machine_ids"].split("|"):
            status = "Операция недоступна по A05"
        elif equip["available"].lower() != "yes" or machine in disabled:
            status = "Недоступен в цехе"
        elif not obs:
            status = "Нет показаний на этот момент"
        elif state not in ("RUN", "IDLE"):
            status = {"FAILURE": "Отказ уже активен", "PLANNED_MAINT": "Плановое ТО",
                      "OTHER_STOP": "Остановка"}.get(state, "Состояние требует проверки")
        else:
            status = ""
        result.append(dict(machine=machine, risk=risk, status=status, values=values, state=state))
    eligible = [r for r in result if not r["status"]]
    if not eligible:
        return result, "Операция заблокирована. Доступных станков для неё нет."
    best = min(eligible, key=lambda r: r["risk"])
    if best["risk"] >= ALERT:
        return result, "У всех доступных станков повышенный риск. Требуется решение технолога."
    return result, f"Предложен {best['machine']}. Наименьшая оценка риска среди доступных станков для этой операции."


def risk_text(risk):
    if risk is None:
        return "—"
    return f"{100*risk:.4g} %".replace(".", ",")
