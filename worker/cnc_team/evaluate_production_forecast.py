"""Суточный прогноз критических событий на CNC Hoelzl et al. (ALLDATA 2023)."""
import argparse
from datetime import timedelta
import json
from pathlib import Path

from .agents._forecast_data import CADENCE, HORIZON
from .train_forecast import ALERT_THRESHOLD, _arrays, _new_booster, _select_depth, _validation_folds


CURRENT = ["abs_current_mean", "current_std"]
CURRENT_CONTEXT = ["abs_current_delta", "current_std_delta"]
EXTERNAL_DEPTHS = tuple(range(1, 9))


def _read_channel(path, sensor, columns):
    import h5py
    import numpy as np
    import pandas as pd

    rows = []
    with h5py.File(path, "r") as data:
        for product_type, product in data[sensor].items():
            for workpiece in product.values():
                timestamps = workpiece["axis1"][:]
                values = workpiece["block0_values"][:]
                if values.shape[1] * 2 != len(columns):
                    raise ValueError(f"Unexpected sensor dimensions for {sensor}: {values.shape}")
                if (len(values) and timestamps[0] <= timestamps[-1]
                        and np.isfinite(values).all()):
                    # Цикл целиком доступен только после последнего измерения.
                    stats = np.column_stack((np.mean(np.abs(values), axis=0), np.std(values, axis=0)))
                    seconds = (timestamps[-1] - timestamps[0]) / 1e9
                    rows.append((timestamps[-1], product_type, seconds, *stats.ravel()))
    rows = pd.DataFrame(rows, columns=["end_ns", "product", "cycle_seconds", *columns])
    rows = rows.sort_values("end_ns").reset_index(drop=True)
    past = rows.groupby("product")[columns].transform(
        lambda cycles: cycles.shift().rolling(128, min_periods=16).median())
    context = (rows[columns] - past) / past.abs().where(past != 0)
    context.columns = CURRENT_CONTEXT if sensor == "spindlemeter" else [f"{name}_delta" for name in columns]
    rows = rows.join(context)
    rows = rows.drop(columns="product")
    rows.index = pd.to_datetime(rows.pop("end_ns"), unit="ns")
    by_window = rows.groupby(rows.index.ceil(pd.Timedelta(CADENCE)))
    summary = by_window.median()
    if sensor == "spindlemeter":
        summary["completed_cycles"] = by_window.size()
    else:
        summary = summary.drop(columns="cycle_seconds")
    return len(rows), summary


def _select_threshold(examples, depth, cutoff):
    import numpy as np
    from sklearn.metrics import f1_score
    from threadpoolctl import threadpool_limits

    scores, labels = [], []
    with threadpool_limits(limits=1):
        for train, validation in _validation_folds(examples, cutoff):
            x_train, y_train = _arrays(np, train)
            x_val, y_val = _arrays(np, validation)
            model = _new_booster(depth, len(train)).fit(x_train, y_train)
            scores.extend(model.predict_proba(x_val)[:, 1])
            labels.extend(y_val)
    if not labels:
        return ALERT_THRESHOLD
    scores = np.array(scores)
    return max((0.15, 0.2, 0.25, 0.3, 0.4, ALERT_THRESHOLD),
               key=lambda threshold: (f1_score(labels, scores >= threshold, zero_division=0), threshold))


def load_signals(current_path, *, speed_path=None, servo_path=None):
    workpieces, measurements = _read_channel(current_path, "spindlemeter", CURRENT)
    signals = list(CURRENT + CURRENT_CONTEXT)
    sensors = {"spindlemeter": workpieces}
    for path, sensor, columns in (
        (speed_path, "spindle", ["abs_spindle_speed_mean", "spindle_speed_std"]),
        (servo_path, "servometer", ["abs_servo_1_mean", "servo_1_std", "abs_servo_2_mean", "servo_2_std"]),
    ):
        if path is not None:
            sensors[sensor], summary = _read_channel(path, sensor, columns)
            measurements = measurements.join(summary, how="left")
            signals.extend(summary.columns)
    return measurements, sensors, signals


def production_grid(measurements, journal):
    import numpy as np
    import pandas as pd

    start, end = measurements.index.min(), measurements.index.max()
    grid = pd.date_range(start, end - HORIZON, freq=CADENCE)
    eligible = np.ones(len(grid), dtype=bool)
    for event in journal.itertuples(index=False):
        eligible &= ~((grid >= event.start) & (grid < event.end))
    return grid[eligible]


def evaluate(current_path, event_path, *, speed_path=None, servo_path=None):
    import numpy as np
    import pandas as pd
    from sklearn.metrics import average_precision_score, f1_score
    from threadpoolctl import threadpool_limits

    measurements, sensors, signals = load_signals(current_path, speed_path=speed_path, servo_path=servo_path)
    journal = pd.read_excel(event_path, usecols=["start", "end", "group"]).sort_values("start")
    # Источник хранит обе шкалы без указания часового пояса.
    # Сопоставляем время как оно записано в файлах, как в эксперименте авторов.
    critical_starts = journal.loc[journal["group"] == 1, "start"].to_numpy(dtype="datetime64[ns]")
    start, end = measurements.index.min(), measurements.index.max()
    cutoff = start + 0.8 * (end - start)
    grid = production_grid(measurements, journal)
    left = np.searchsorted(critical_starts, grid.to_numpy(), side="right")
    right = np.searchsorted(critical_starts, (grid + HORIZON).to_numpy(), side="right")
    data = measurements.reindex(grid)
    available = data[CURRENT].notna().all(axis=1).to_numpy()
    early = (grid + HORIZON < cutoff) & available
    late = grid >= cutoff
    test = late & available
    target = left < right
    if len(set(target[early])) != 2 or len(set(target[test])) != 2:
        raise ValueError("Для сравнения нужны оба класса на обучении и на позднем отрезке.")
    all_events = {event for i in np.flatnonzero(late) for event in range(left[i], right[i])}

    def score_model(matrix, depths, *, rank_by_precision=False):
        examples = [(grid[i], matrix[i], int(left[i]) if target[i] else None)
                    for i in np.flatnonzero(early)]
        depth, selection = _select_depth(examples, cutoff, None, depths=depths,
                                         rank_by_precision=rank_by_precision)
        tuned_threshold = _select_threshold(examples, depth, cutoff)
        with threadpool_limits(limits=1):
            model = _new_booster(depth, int(early.sum())).fit(matrix[early], target[early])
            scores = model.predict_proba(matrix[test])[:, 1]
        results = {}
        for threshold in sorted({ALERT_THRESHOLD, tuned_threshold}):
            alarms = scores >= threshold
            predicted = np.zeros(len(grid), dtype=bool)
            predicted[test] = alarms
            lead = {}
            for i in np.flatnonzero(predicted):
                for event in range(left[i], right[i]):
                    hours = (pd.Timestamp(critical_starts[event]) - grid[i]) / timedelta(hours=1)
                    lead[event] = max(lead.get(event, 0), hours)
            results[threshold] = {
                "f1_covered": float(f1_score(target[test], alarms, zero_division=0)),
                "false_alarm_points": int((predicted & ~target).sum()),
                "critical_events_warned": len(lead), "lead_hours": sorted(lead.values()),
                "critical_events_warned_at_least_6h": sum(hours >= 6 for hours in lead.values()),
            }
        return {"max_depth": depth, "depth_selection": selection, "tuned_threshold": tuned_threshold,
                "average_precision_covered": float(average_precision_score(target[test], scores)),
                "by_threshold": results}

    models = {
        "current": score_model(data[CURRENT].to_numpy(), EXTERNAL_DEPTHS[:5]),
        "current_and_product_context": score_model(data[CURRENT + CURRENT_CONTEXT].to_numpy(), EXTERNAL_DEPTHS[:5]),
    }
    if len(sensors) > 1:
        baseline = measurements[signals].rolling("24h", closed="left", min_periods=4).median()
        history = (measurements[signals] - baseline).add_suffix("_vs_previous_24h").reindex(grid)
        models["available_sensor_channels"] = score_model(data[signals].to_numpy(), EXTERNAL_DEPTHS,
                                                          rank_by_precision=True)
        full_matrix = data.join(history)[[*signals, *history.columns, "cycle_seconds", "completed_cycles"]].to_numpy()
        for last_depth in (5, 8):
            models[f"available_sensor_channels_and_history_through_depth_{last_depth}"] = score_model(
                full_matrix, EXTERNAL_DEPTHS[:last_depth], rank_by_precision=True)
    return {
        "workpieces": sensors["spindlemeter"], "sensor_workpieces": sensors,
        "critical_events_in_journal": len(critical_starts),
        "start": start.isoformat(), "end": end.isoformat(), "split": cutoff.isoformat(),
        "training_points": int(early.sum()), "eligible_late_points": int(late.sum()),
        "forecast_late_points": int(test.sum()), "positive_late_points_with_forecast": int(target[test].sum()),
        "positive_rate_covered": float(target[test].mean()),
        "critical_events_within_late_horizons": len(all_events),
        **models,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--current", type=Path, required=True)
    parser.add_argument("--events", type=Path, required=True)
    parser.add_argument("--speed", type=Path, help="Дополнительный архив оборотов после распаковки.")
    parser.add_argument("--servo", type=Path, help="Дополнительный архив тока сервопривода после распаковки.")
    args = parser.parse_args()
    print(json.dumps(evaluate(args.current, args.events, speed_path=args.speed, servo_path=args.servo), indent=2))


if __name__ == "__main__":
    main()
