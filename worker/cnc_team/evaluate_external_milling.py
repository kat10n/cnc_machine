"""Проверка на отложенных инструментах Haas VF-1 с готовой таблицей Figshare."""
import argparse
from collections import defaultdict
import csv
from hashlib import sha256
import json
from pathlib import Path
from statistics import median

import numpy as np
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, f1_score
from sklearn.model_selection import LeaveOneGroupOut
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from threadpoolctl import threadpool_limits


def load(path):
    with path.open(encoding="utf-8-sig", newline="") as file:
        reader = csv.reader(file, delimiter=";")
        next(reader)
        names = next(reader)
        records = [dict(zip(names, values, strict=True)) for values in reader]

    channels = {
        "vibration": [name for name in names if name.startswith("Accelerometer - Spindle ")
                      and name.endswith(" - std")],
        "current": [name for name in names if name.startswith("Current - Spindle ")
                    and name.rsplit(" - ", 1)[-1] in {"mean", "std"}],
    }
    if (len(channels["vibration"]), len(channels["current"])) != (3, 6):
        raise ValueError("Не найдены ожидаемые признаки ускорения и тока шпинделя.")
    channels["combined"] = channels["vibration"] + channels["current"]
    remaining = np.array([int(row["CycleToFailure"]) for row in records])
    tools = np.array([row["TollIndex"] for row in records])
    cycles = np.array([int(row["NumberOfCycle"]) for row in records])
    eligible = remaining > 0
    matrices = {name: np.array([[float(row[col].replace(",", ".")) for col in columns]
                                for row in records])[eligible]
                for name, columns in channels.items()}
    return matrices, tools[eligible], remaining[eligible], cycles[eligible], {
        "cycles_in_source": len(records), "tools_in_source": len(set(tools)),
        "excluded_failure_cycles": int(np.count_nonzero(~eligible)), "columns": channels,
    }


def experiment(path):
    matrices, tools, remaining, cycles, info = load(path)
    y = remaining <= 5
    report = {
        **info, "source_sha256": sha256(path.read_bytes()).hexdigest(), "cycles": len(y),
        "tools": len(set(tools)), "positive_cycles": int(y.sum()),
        "positive_fraction": float(y.mean()), "models": {},
    }
    for features, data in matrices.items():
        for kind in ("logit", "boosting"):
            scores = _group_scores(data, y, tools, kind)
            report["models"][f"{kind}_{features}"] = _summary(y, scores, scores >= 0.5, tools, remaining)
    report["models"]["boosting_combined_nested_threshold"] = _nested_threshold(
        matrices["combined"], y, tools, remaining)
    report["commissioning_experiment"] = _commissioning(
        matrices["combined"], y, tools, remaining, cycles)
    return report


def _classifier(kind):
    if kind == "logit":
        return make_pipeline(StandardScaler(), LogisticRegression(C=1, class_weight="balanced"))
    return HistGradientBoostingClassifier(
        max_depth=2, max_iter=50, min_samples_leaf=20, early_stopping=False,
        class_weight="balanced", random_state=0,
    )


def _group_scores(data, y, tools, kind):
    scores = np.zeros(len(y))
    for train, test in LeaveOneGroupOut().split(data, y, tools):
        model = _classifier(kind).fit(data[train], y[train])
        scores[test] = model.predict_proba(data[test])[:, 1]
    return scores


def _summary(y, scores, predicted, tools, remaining):
    hits = predicted & y
    leads = {tool: int(remaining[hits & (tools == tool)].max()) for tool in sorted(set(tools[hits]))}
    return {
        "f1": f1_score(y, predicted, zero_division=0), "average_precision": average_precision_score(y, scores),
        "tp": int(hits.sum()), "fp": int((predicted & ~y).sum()), "fn": int((~predicted & y).sum()),
        "tools_with_warning": len(leads), "first_warning_cycles": leads,
    }


def _nested_threshold(data, y, tools, remaining):
    """Выбрать порог на внутренних разбиениях без проверяемой фрезы."""
    scores = np.zeros(len(y))
    predicted = np.zeros(len(y), dtype=bool)
    thresholds = {}
    candidates = (0.5, 0.55, 0.6, 0.65, 0.7, 0.75, 0.8, 0.85, 0.9, 0.95)
    for train, test in LeaveOneGroupOut().split(data, y, tools):
        internal = _group_scores(data[train], y[train], tools[train], "boosting")
        threshold = max(candidates, key=lambda limit: (
            f1_score(y[train], internal >= limit, zero_division=0), limit,
        ))
        model = _classifier("boosting").fit(data[train], y[train])
        scores[test] = model.predict_proba(data[test])[:, 1]
        predicted[test] = scores[test] >= threshold
        thresholds[tools[test][0]] = threshold
    return {**_summary(y, scores, predicted, tools, remaining), "threshold_by_held_out_tool": thresholds}


def _commissioning(data, y, tools, remaining, cycles):
    """Нормализация заведомо по прошлым наблюдениям каждой фрезы."""
    warmup = 5
    enough = np.zeros(len(y), dtype=bool)
    relative = np.zeros_like(data)
    for tool in np.unique(tools):
        rows = np.flatnonzero(tools == tool)
        rows = rows[np.argsort(cycles[rows])]
        baseline = np.median(data[rows[:warmup]], axis=0)
        enough[rows[warmup:]] = True
        relative[rows[warmup:]] = ((data[rows[warmup:]] - baseline)
                                   / np.maximum(np.abs(baseline), 1e-9))
    labels, groups, life = y[enough], tools[enough], remaining[enough]
    variants = {
        "raw_same_cohort": data[enough],
        "relative": relative[enough],
        "raw_and_relative": np.column_stack((data[enough], relative[enough])),
    }
    result = {"warmup_cycles_per_tool": warmup, "cycles": len(labels),
              "positive_cycles": int(labels.sum()), "models": {}}
    for name, features in variants.items():
        scores = _group_scores(features, labels, groups, "boosting")
        result["models"][name] = _summary(labels, scores, scores >= 0.5, groups, life)
    return result


def thermal_lag(path):
    """Положительный лаг означает, что вибрация взята позже температуры."""
    with path.open(encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file)
        columns = ("time", "smtemp", "smvrms", "Spindle_Speed")
        if not set(columns).issubset(reader.fieldnames or ()):
            raise ValueError(f"{path.name}: нет синхронных температуры и вибрации шпинделя.")
        readings = []
        for row in reader:
            try:
                values = tuple(float(row[name]) for name in columns)
            except (TypeError, ValueError):
                continue
            if np.all(np.isfinite(values)):
                readings.append(values)
    if not readings:
        raise ValueError(f"{path.name}: нет строк с числовыми показаниями.")

    bins = defaultdict(list)
    for sec, *signals in readings:
        bins[int(sec // 10)].append(signals)
    levels = {slot: tuple(median(channel) for channel in zip(*values, strict=True))
              for slot, values in bins.items()}

    def comparable_speed(a, b):
        return min(a, b) >= 200 and abs(a - b) <= 0.1 * max(a, b)

    changes = {}
    for slot, (temperature, vibration, speed) in levels.items():
        if slot - 1 in levels:
            before_temp, before_vib, before_speed = levels[slot - 1]
            if comparable_speed(speed, before_speed):
                changes[slot] = (temperature - before_temp, vibration - before_vib, speed)

    def scan(series, restrict_speed):
        report = {}
        for seconds in range(-300, 301, 10):
            offset = seconds // 10
            pairs = [(value[0], other[1]) for slot, value in series.items()
                     if (other := series.get(slot + offset)) is not None
                     and (not restrict_speed or comparable_speed(value[2], other[2]))]
            data = np.array(pairs)
            correlation = (float(np.corrcoef(data.T)[0, 1])
                           if len(data) >= 20 and np.all(data.std(axis=0) > 1e-12) else None)
            report[str(seconds)] = {"pairs": len(data), "pearson": correlation}
        return report

    return {
        "file": path.name, "duration_seconds": readings[-1][0] - readings[0][0],
        "input_rows": len(readings), "ten_second_bins": len(levels),
        "levels": scan(levels, restrict_speed=False),
        "changes_at_comparable_speed": scan(changes, restrict_speed=True),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--mtc", type=Path, nargs="+", default=[])
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    with threadpool_limits(limits=1):
        report = experiment(args.data)
        if args.mtc:
            report["thermal_lag"] = [thermal_lag(path) for path in args.mtc]
    with args.out.open("x", encoding="utf-8", newline="\n") as file:
        file.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(args.out)


if __name__ == "__main__":
    main()
