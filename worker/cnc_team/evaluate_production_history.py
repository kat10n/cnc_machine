"""Проверка суточного прогноза ЧПУ по телеметрии и завершённым событиям."""
import argparse
from datetime import timedelta
import json
from pathlib import Path

from .agents._forecast_data import CADENCE, HORIZON, parse_time, read_failures, read_readings
from .evaluate_forecast import examples as a08_examples, summarize
from .evaluate_production_forecast import CURRENT, load_signals, production_grid
from .intake import build_manifest, read_verified
from .train_forecast import _arrays, _new_booster, _validation_folds


def _journal_history(index, journal, delay):
    import numpy as np
    import pandas as pd

    finished = journal.dropna(subset=["date", "end"]).copy()
    # Метка события становится известна после обнаружения и завершения, плюс запас.
    finished["available"] = finished[["date", "end"]].max(axis=1) + delay
    features = {}
    for group in (None, 1, 2, 3, 4, 5):
        records = finished if group is None else finished[finished["group"] == group]
        known = records["available"].sort_values().to_numpy(dtype="datetime64[ns]")
        right = np.searchsorted(known, index.to_numpy(), side="right")
        name = "all" if group is None else str(group)
        for hours in (12, 24, 72, 168):
            left = np.searchsorted(known, (index - timedelta(hours=hours)).to_numpy(), side="right")
            features[f"incidents_{name}_{hours}h"] = right - left
    return pd.DataFrame(features, index=index)


def _sensor_history(measurements, signals):
    data = measurements.copy()
    for hours in (6, 12, 24, 72):
        history = measurements[signals].rolling(f"{hours}h", closed="left", min_periods=1).median()
        data = data.join((measurements[signals] - history).add_suffix(f"_change_{hours}h"))
    cycles = measurements["completed_cycles"]
    for hours in (12, 24, 72):
        data[f"cycles_{hours}h"] = cycles.rolling(f"{hours}h", min_periods=1).sum()
    return data


def _cycle_shape(path):
    import h5py
    import numpy as np
    import pandas as pd

    names = ["peak_current", "current_step", "current_finish_ratio", "duration"]
    cycles = []
    with h5py.File(path, "r") as source:
        for product, workpieces in source["spindlemeter"].items():
            for cycle in workpieces.values():
                values = np.abs(cycle["block0_values"][:, 0])
                if len(values) < 6 or not np.isfinite(values).all():
                    continue
                times = cycle["axis1"][:]
                third = len(values) // 3
                duration = (times[-1] - times[0]) / 1e9
                finish_ratio = np.mean(values[-third:]) / max(np.mean(values[:third]), 1.0)
                cycles.append((times[-1], product, np.quantile(values, 0.95),
                               np.mean(np.abs(np.diff(values))), finish_ratio, duration))
    table = pd.DataFrame(cycles, columns=["end_ns", "product", *names]).sort_values("end_ns")
    past = table.groupby("product")[names].transform(lambda group: group.shift().rolling(128, min_periods=16).median())
    deviations = (table[names] - past).abs() / past.abs().where(past.abs() > 1e-9)
    deviations.index = pd.DatetimeIndex(pd.to_datetime(table["end_ns"], unit="ns")).ceil(pd.Timedelta(CADENCE))
    grouped = deviations.groupby(level=0)
    return grouped.median().add_prefix("typical_").join(grouped.quantile(0.9).add_prefix("tail_"))


def _shared_load(signal, *, min_periods=4, use_longer_window=False):
    import pandas as pd

    features = {}
    for hours in (12, 24, 72):
        history = signal.rolling(f"{hours}h", closed="left", min_periods=min_periods)
        median = history.median()
        magnitude = history.quantile(0.9).clip(lower=1e-9)
        features[f"relative_level_{hours}h"] = (signal - median) / magnitude
    result = pd.DataFrame(features, index=signal.index)
    return result.bfill(axis=1) if use_longer_window else result


def _a08_load_data(root):
    import numpy as np
    import pandas as pd

    manifest = build_manifest(root, part_id="NP-04")
    cutoff = parse_time("2026-11-19T00:00:00+03:00")
    history = read_readings(read_verified(root, manifest, "A08"), "A08", manifest.as_of)
    failures = read_failures(read_verified(root, manifest, "A09"), "A09", manifest.as_of)
    labels = a08_examples(history, failures)
    values, targets = [], []
    for machine, rows in history.items():
        readings = {row.time: row.measurements[0] for row in rows
                    if row.state == "RUN" and row.time + HORIZON < cutoff}
        for time, features in _shared_load(pd.Series(readings, dtype=float)).iterrows():
            key = machine, time
            if key in labels:
                values.append(features.to_numpy())
                targets.append(labels[key] is not None)
    return np.asarray(values), np.asarray(targets)


def _evaluate_model(matrix, grid, labels, train, test, cutoff, *, donor=None, alert_budget=None):
    import numpy as np
    from sklearn.metrics import average_precision_score, f1_score
    from threadpoolctl import threadpool_limits

    examples = [(grid[i], matrix[i], labels[i][0] if labels[i] else None) for i in np.flatnonzero(train)]
    folds = _validation_folds(examples, cutoff)
    if len(folds) < 2:
        raise ValueError("Для подбора нужны хотя бы два временных блока с обоими классами.")

    def fit(depth, values, targets):
        model = _new_booster(depth, len(targets))
        if donor is None:
            return model.fit(values, targets)
        donor_values, donor_targets = donor
        weights = np.r_[np.ones(len(targets)), np.full(len(donor_targets), 0.25 * len(targets) / len(donor_targets))]
        return model.fit(np.vstack((values, donor_values)), np.r_[targets, donor_targets], sample_weight=weights)

    candidates = []
    with threadpool_limits(limits=1):
        for depth in (1, 2, 3, 4):
            validation, scores = [], []
            for before, after in folds:
                x_train, y_train = _arrays(np, before)
                x_val, y_val = _arrays(np, after)
                model = fit(depth, x_train, y_train)
                validation.extend(y_val)
                scores.extend(model.predict_proba(x_val)[:, 1])
            scores = np.asarray(scores)
            for threshold in np.arange(0.10, 0.51, 0.025):
                f1 = f1_score(validation, scores >= threshold, zero_division=0)
                candidates.append((float(f1), -depth, float(threshold)))
        early_f1, negative_depth, threshold = max(candidates)
        depth = -negative_depth
        y_train = [bool(labels[i]) for i in np.flatnonzero(train)]
        model = fit(depth, matrix[train], y_train)
        estimates = model.predict_proba(matrix[test])[:, 1].tolist()
    test_labels = [labels[i] for i in np.flatnonzero(test)]
    keys = [("CNC", time) for time in grid[test]]
    result = summarize(keys, test_labels, estimates, threshold=threshold)
    actual = [bool(events) for events in test_labels]
    report = {**result, "threshold": round(threshold, 3), "max_depth": depth, "early_f1": early_f1,
              "average_precision": float(average_precision_score(actual, estimates)),
              "events_warned_at_least_6h": sum(hours >= 6 for hours in result["lead_hours"].values())}
    if alert_budget is not None:
        budget = min(alert_budget, len(estimates))
        if budget < 1:
            raise ValueError("Для сравнения нужен положительный лимит тревог и непустая проверка.")
        ranked = np.argsort(-np.asarray(estimates), kind="stable")
        alerts = np.zeros(len(estimates), dtype=int)
        alerts[ranked[:budget]] = 1
        matched = summarize(keys, test_labels, alerts.tolist())
        border = estimates[ranked[budget - 1]]
        above = [i for i, score in enumerate(estimates) if score > border]
        tied = [i for i, score in enumerate(estimates) if score == border]
        tied_count = budget - len(above)
        tied_positives = sum(actual[i] for i in tied)
        expected_tp = sum(actual[i] for i in above) + tied_count * tied_positives / len(tied)
        report["equal_alert_budget"] = {
            **matched, "alerts": budget, "tied_scores_at_boundary": len(tied),
            "f1_with_random_tie_breaking": 2 * expected_tp / (budget + sum(actual)),
            "events_warned_at_least_6h": sum(hours >= 6 for hours in matched["lead_hours"].values()),
        }
    return report


def experiment(measurements, journal, *, cycle_shape=None, synthetic=None, alert_budget=None):
    import numpy as np
    from threadpoolctl import threadpool_limits
    from .agents._forecast_data import Failure

    start, end = measurements.index.min(), measurements.index.max()
    cutoff = start + 0.8 * (end - start)
    grid = production_grid(measurements, journal)
    critical = [Failure(str(i), "CNC", event.start, event.end) for i, event in
                journal.sort_values("start").iterrows() if event["group"] == 1]
    labels = [tuple(event for event in critical if time < event.start <= time + HORIZON) for time in grid]
    availability = measurements[CURRENT].reindex(grid).notna().all(axis=1).to_numpy()
    train = (grid + HORIZON < cutoff) & availability
    test = (grid >= cutoff) & availability
    signals = [name for name in measurements if name not in ("cycle_seconds", "completed_cycles")]
    sensors = _sensor_history(measurements, signals).reindex(grid)
    completed = _journal_history(grid, journal, timedelta(hours=3))
    delayed = _journal_history(grid, journal, timedelta(hours=24))
    cohorts = {"sensors": sensors, "journal_3h": completed,
               "sensors_and_journal_3h": sensors.join(completed),
               "sensors_and_journal_24h": sensors.join(delayed)}
    if cycle_shape is not None:
        cohorts["sensors_and_cycle_shape"] = sensors.join(cycle_shape)
    weighted = {}
    transfer_details = {}
    short_history = {}
    if synthetic is not None:
        shared = _shared_load(measurements["abs_current_mean"]).reindex(grid)
        donor = _a08_load_data(synthetic)
        with threadpool_limits(limits=1):
            auxiliary = _new_booster(2, len(donor[1])).fit(*donor)
            prior = auxiliary.predict_proba(shared.to_numpy())[:, 1]
        cohorts["relative_load_real_only"] = shared
        cohorts["real_sensors_and_relative_load"] = sensors.join(shared)
        cohorts["real_sensors_and_a08_score"] = sensors.join(shared.assign(a08_load_score=prior))
        weighted["relative_load_real_plus_weighted_a08"] = _evaluate_model(
            shared.to_numpy(), grid, labels, train, test, cutoff, donor=donor)
        transfer_details = {"a08_training_points": len(donor[1]), "a08_positive_points": int(donor[1].sum()),
                            "relative_weight_of_donor": 0.25}
        if alert_budget is not None:
            early_cut = start + (cutoff - start) / 2
            smaller = (grid + HORIZON < early_cut) & availability
            short_history = {"short_real_history": {
                "training_points": int(smaller.sum()), "cutoff": early_cut.isoformat(),
                "models": {name: _evaluate_model(cohorts[name].to_numpy(), grid, labels, smaller, test,
                                                 early_cut, alert_budget=alert_budget)
                           for name in ("real_sensors_and_relative_load", "real_sensors_and_a08_score")},
            }}
    return {
        "split": cutoff.isoformat(), "training_points": int(np.sum(train)),
        "late_eligible_points": int(np.sum(grid >= cutoff)),
        "late_positive_points": sum(bool(labels[i]) for i in np.flatnonzero(test)),
        **transfer_details,
        **short_history,
        "models": {**{name: _evaluate_model(data.to_numpy(), grid, labels, train, test, cutoff,
                                            alert_budget=alert_budget)
                      for name, data in cohorts.items()}, **weighted},
    }


def main():
    import pandas as pd

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True, help="Каталог HDF5 и Events.xlsx.")
    parser.add_argument("--prepared-windows", action="store_true", help="Прочитать уже агрегированные окна.")
    parser.add_argument("--cycle-shape", action="store_true", help="Обработать форму тока в сырых циклах.")
    parser.add_argument("--synthetic", type=Path, help="Добавить проверку переноса с комплекта NP-04.")
    parser.add_argument("--alert-budget", type=int, help="Сравнить верхние N оценок риска после прогона.")
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    if args.alert_budget is not None and args.alert_budget < 1:
        parser.error("--alert-budget должен быть больше нуля.")
    root = args.data
    if args.prepared_windows:
        current, servo = (pd.read_csv(root / f"{sensor}-windows.csv", parse_dates=["timestamp"], index_col="timestamp")
                          for sensor in ("spindlemeter", "servometer"))
        measurements = current.join(servo, how="left")
    else:
        measurements, _, _ = load_signals(root / "spindlemeter.h5", servo_path=root / "servometer.h5")
    journal = pd.read_excel(root / "Events.xlsx", usecols=["date", "start", "end", "group"])
    shape = _cycle_shape(root / "spindlemeter.h5") if args.cycle_shape else None
    report = json.dumps(experiment(measurements, journal, cycle_shape=shape, synthetic=args.synthetic,
                                   alert_budget=args.alert_budget),
                        ensure_ascii=False, indent=2)
    with args.out.open("x", encoding="utf-8") as stream:
        stream.write(report + "\n")
    print(report)


if __name__ == "__main__":
    main()
