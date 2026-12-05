"""Разбор ошибок и проверка подтверждения тревог на реальном ЧПУ."""
import argparse
from datetime import timedelta
from itertools import product
import json
from pathlib import Path

from .agents._forecast_data import CADENCE, HORIZON, Failure
from .evaluate_forecast import summarize
from .evaluate_production_forecast import CURRENT, load_signals, production_grid
from .evaluate_production_history import _sensor_history
from .train_forecast import _new_booster, _validation_folds


def _score_variants(matrix, grid, horizon_targets, train, test, depth):
    import numpy as np

    estimates = {}
    for hours in (6, 12, 24):
        labels = horizon_targets[hours][train]
        model = _new_booster(depth, len(train)).fit(matrix[train], labels)
        estimates[hours] = model.predict_proba(matrix[test])[:, 1]
    direct = estimates[24]
    combined = 0.65 * direct + 0.25 * estimates[12] + 0.10 * estimates[6]
    confirmed = np.zeros(len(test))
    for position in range(1, len(test)):
        if grid[test[position]] - grid[test[position - 1]] == CADENCE:
            confirmed[position] = min(direct[position], direct[position - 1])
    return {"direct_24h": direct, "mix_6h_12h_24h": combined, "two_consecutive_24h": confirmed,
            "strong_or_confirmed": np.maximum(direct - 0.05, confirmed)}


def _error_breakdown(grid, estimates, labels, counts, limits, threshold):
    groups = {}
    for name, lower, upper in (("low_production", -1, limits[0]), ("middle_production", *limits),
                               ("high_production", limits[1], float("inf"))):
        positions = [i for i, count in enumerate(counts) if lower < count <= upper]
        positives = sum(bool(labels[i]) for i in positions)
        alarms = [i for i in positions if estimates[i] >= threshold]
        tp = sum(bool(labels[i]) for i in alarms)
        groups[name] = {"points": len(positions), "positives": positives, "tp": tp,
                        "fp": len(alarms) - tp, "fn": positives - tp}
    negative_alerts = [time.isoformat() for time, estimate, label in zip(grid, estimates, labels, strict=True)
                       if estimate >= threshold and not label]
    return {"by_completed_cycles_per_3h": groups, "false_alarm_times": negative_alerts}


def experiment(measurements, journal):
    import numpy as np
    from sklearn.metrics import average_precision_score, f1_score
    from threadpoolctl import threadpool_limits

    start, end = measurements.index.min(), measurements.index.max()
    cutoff = start + 0.8 * (end - start)
    grid = production_grid(measurements, journal)
    critical = [Failure(str(i), "CNC", event.start, event.end) for i, event in
                journal.sort_values("start").iterrows() if event["group"] == 1]
    labels = [tuple(event for event in critical if time < event.start <= time + HORIZON) for time in grid]
    targets = {hours: np.asarray([any(event.start <= time + timedelta(hours=hours) for event in events)
                                  for time, events in zip(grid, labels, strict=True)])
               for hours in (6, 12, 24)}
    signals = [name for name in measurements if name not in ("cycle_seconds", "completed_cycles")]
    matrix = _sensor_history(measurements, signals).reindex(grid).to_numpy()
    available = measurements[CURRENT].reindex(grid).notna().all(axis=1).to_numpy()
    train = np.flatnonzero((grid + HORIZON < cutoff) & available)
    test = np.flatnonzero((grid >= cutoff) & available)
    cycle_counts = measurements["completed_cycles"].reindex(grid).to_numpy()
    examples = [(grid[i], i, labels[i][0] if labels[i] else None) for i in train]
    folds = [(np.array([row[1] for row in early]), np.array([row[1] for row in later]))
             for early, later in _validation_folds(examples, cutoff)]
    if len(folds) < 2:
        raise ValueError("Для проверки нужны как минимум два ранних блока.")
    regime_limits = np.quantile(cycle_counts[folds[0][0]], [0.25, 0.75])
    regimes = np.digitize(cycle_counts, regime_limits, right=True)
    early_test = np.concatenate([after for _, after in folds])
    calibrated = {}
    direct_scores = {}
    with threadpool_limits(limits=1):
        for depth in (1, 2, 3, 4):
            accumulated = {}
            for before, after in folds:
                for name, scores in _score_variants(matrix, grid, targets, before, after, depth).items():
                    accumulated.setdefault(name, []).extend(scores)
            reference = np.concatenate([targets[24][after] for _, after in folds])
            for name, scores in accumulated.items():
                scores = np.asarray(scores)
                if name == "direct_24h":
                    direct_scores[depth] = scores
                best = max((float(f1_score(reference, scores >= threshold, zero_division=0)), -depth, threshold)
                           for threshold in np.arange(0.10, 0.51, 0.025).tolist())
                calibrated[name] = max(calibrated.get(name, best), best)
        predictions = {depth: _score_variants(matrix, grid, targets, train, test, depth)
                       for depth in {-item[1] for item in calibrated.values()}}
    late_labels = [labels[i] for i in test]
    late_grid = grid[test]
    limits = np.quantile(cycle_counts[train], [0.25, 0.75]).tolist()
    keys = [("CNC", time) for time in late_grid]
    _, direct_negative_depth, direct_threshold = calibrated["direct_24h"]
    direct_depth = -direct_negative_depth
    offsets = (0.0, 0.025, 0.05)
    regime_candidates = []
    for combination in product(offsets, repeat=3):
        thresholds = direct_threshold + np.asarray(combination)
        flags = direct_scores[direct_depth] >= thresholds[regimes[early_test]]
        score = float(f1_score(targets[24][early_test], flags, zero_division=0))
        regime_candidates.append((score, -sum(combination), combination))
    early_f1, _, best_offsets = max(regime_candidates)
    thresholds = direct_threshold + np.asarray(best_offsets)
    regime_scores = predictions[direct_depth]["direct_24h"] - thresholds[regimes[test]] + direct_threshold
    predictions[direct_depth]["thresholds_by_production"] = regime_scores
    calibrated["thresholds_by_production"] = (early_f1, -direct_depth, direct_threshold)
    # Закрытое событие может быть известно позднее его окончания.
    closed = journal.loc[journal["group"] == 1, ["date", "end"]].dropna()
    recorded = (closed.max(axis=1) + timedelta(hours=3)).sort_values().to_numpy(dtype="datetime64[ns]")
    recent_closure = (np.searchsorted(recorded, grid.to_numpy(), side="right")
                      > np.searchsorted(recorded, (grid - HORIZON).to_numpy(), side="right"))
    closure_candidates = []
    for uplift in (0.0, 0.025, 0.05, 0.075, 0.10):
        flags = direct_scores[direct_depth] >= direct_threshold + recent_closure[early_test] * uplift
        score = float(f1_score(targets[24][early_test], flags, zero_division=0))
        closure_candidates.append((score, -uplift))
    early_f1, negative_uplift = max(closure_candidates)
    uplift = -negative_uplift
    predictions[direct_depth]["threshold_after_closed_failure"] = (
        predictions[direct_depth]["direct_24h"] - recent_closure[test] * uplift)
    calibrated["threshold_after_closed_failure"] = (early_f1, -direct_depth, direct_threshold)
    report = {}
    for name, (early_f1, negative_depth, threshold) in calibrated.items():
        estimates = predictions[-negative_depth][name].tolist()
        stats = summarize(keys, late_labels, estimates, threshold=threshold)
        report[name] = {**stats, "ap": float(average_precision_score(targets[24][test], estimates)),
                        "early_f1": early_f1, "depth": -negative_depth, "threshold": float(threshold),
                        "warned_at_least_6h": sum(lead >= 6 for lead in stats["lead_hours"].values()),
                        **_error_breakdown(late_grid, estimates, late_labels, cycle_counts[test], limits, threshold)}
    late_events = sorted({event for events in late_labels for event in events}, key=lambda event: event.start)
    clusters = sum(index == 0 or event.start - late_events[index - 1].start > HORIZON
                   for index, event in enumerate(late_events))
    false_alarm_times = [time for time, estimate, label in
                         zip(late_grid, predictions[direct_depth]["direct_24h"], late_labels, strict=True)
                         if estimate >= direct_threshold and not label]
    error_timing = {
        "within_24h_after_failure_ended": sum(
            any(event.end is not None and event.end <= time <= event.end + HORIZON for event in critical)
            for time in false_alarm_times),
        "24_to_48h_before_a_failure": sum(
            any(time + HORIZON < event.start <= time + 2 * HORIZON for event in critical)
            for time in false_alarm_times),
    }
    return {"training_points": len(train), "late_points": len(test), "late_events": len(late_events),
            "late_event_clusters_with_24h_gap": int(clusters), "cycles_per_3h_early_quartiles": limits,
            "regime_thresholds": {"limits_from_first_training_fold": regime_limits.tolist(),
                                  "thresholds": thresholds.tolist()},
            "added_threshold_after_closed_failure": uplift, "baseline_false_alarm_timing": error_timing,
            "models": report}


def main():
    import pandas as pd

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--prepared-windows", action="store_true")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.prepared_windows:
        current, servo = (pd.read_csv(args.data / f"{name}-windows.csv", parse_dates=["timestamp"],
                                     index_col="timestamp") for name in ("spindlemeter", "servometer"))
        measurements = current.join(servo, how="left")
    else:
        measurements, _, _ = load_signals(args.data / "spindlemeter.h5", servo_path=args.data / "servometer.h5")
    journal = pd.read_excel(args.data / "Events.xlsx", usecols=["date", "start", "end", "group"])
    result = json.dumps(experiment(measurements, journal), ensure_ascii=False, indent=2)
    with args.out.open("x", encoding="utf-8") as stream:
        stream.write(result + "\n")
    print(result)


if __name__ == "__main__":
    main()
