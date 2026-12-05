"""CatBoost как классификатор на втором этапе каскада, обученного на реальном ЧПУ."""
import argparse
from dataclasses import replace
import json
from pathlib import Path

from .agents._forecast_data import HORIZON, parse_time, read_failures, read_readings
from .evaluate_production_forecast import load_signals
from .evaluate_production_history import _shared_load
from .intake import build_manifest, read_verified
from .train_forecast import _new_booster
from .train_forecast_cascade import (
    MAX_FOLLOWUP, _fit_survival, _history_landmarks, _production_landmarks,
    _stage2_blocks, _summary, _threshold,
)


def _catboost(depth, iterations):
    from catboost import CatBoostClassifier

    return CatBoostClassifier(depth=depth, iterations=iterations, learning_rate=0.05, random_seed=42,
                              thread_count=1, verbose=False, allow_writing_files=False)


def _fit_classifiers(rows, split, end, *, stage1):
    import numpy as np
    from sklearn.metrics import average_precision_score, f1_score
    from threadpoolctl import threadpool_limits

    configurations = {"hgb": (None, None),
                      **{f"catboost_d{depth}_{trees}": (depth, trees)
                         for depth in (2, 3, 4) for trees in (100, 250)}}

    def fit(name, features, labels):
        depth, trees = configurations[name]
        estimator = _new_booster(2, len(labels)) if depth is None else _catboost(depth, trees)
        return estimator.fit(features, labels)

    with threadpool_limits(limits=1):
        usable = [row for row in rows if all(value is not None for value in row.values)]
        features, labels, validation = [], [], []
        predictions = {name: [] for name in configurations}
        for block, stage1_features, _ in _stage2_blocks(usable, split, stage1):
            augmented = [(*row.values, *scores) for row, scores in zip(block, stage1_features, strict=True)]
            targets = [bool(row.labels_24h) for row in block]
            if len(set(labels)) == 2:
                for name, scores in predictions.items():
                    scores.extend(fit(name, features, labels).predict_proba(augmented)[:, 1])
                validation.extend(targets)
            features.extend(augmented)
            labels.extend(targets)
        if len(set(validation)) < 2:
            raise ValueError("Недостаточно ранних блоков с обоими классами.")

        selection = {}
        for name, scores in predictions.items():
            threshold = _threshold(validation, scores)
            f1 = float(f1_score(validation, [score >= threshold for score in scores], zero_division=0))
            numeric = np.asarray(scores)
            # Диагностический порог при ограничении нагрузки по ранней проверке.
            budget_threshold = max((cut for cut in set(scores) if np.mean(numeric >= cut) <= 0.5),
                                   key=lambda cut: (f1_score(validation, numeric >= cut, zero_division=0), cut),
                                   default=float(np.nextafter(numeric.max(), np.inf)))
            selection[name] = {"threshold": threshold, "early_f1": f1,
                               "early_ap": float(average_precision_score(validation, scores)),
                               "threshold_with_early_alarm_limit": float(budget_threshold)}
        best = max((name for name in configurations if name != "hgb"),
                   key=lambda name: (selection[name]["early_f1"], selection[name]["early_ap"],
                                     -configurations[name][0], -configurations[name][1]))
        survival, counts = _fit_survival([row for row in usable if row.time + MAX_FOLLOWUP < split], split,
                                         method=stage1)
        models = {name: fit(name, features, labels) for name in ("hgb", best)}
    thresholds = {name: selection[name]["threshold"] for name in models}
    late = [row for row in rows if split <= row.time and row.time + HORIZON <= min(end, row.end)]
    return survival, models, thresholds, late, {
        "stage1_training": counts, "stage2_training_points": len(labels),
        "stage2_training_positive_points": sum(labels), "early_validation_points": len(validation),
        "selection": selection, "catboost_selected": best,
    }


def _evaluate(rows, survival, estimator, threshold):
    from sklearn.metrics import average_precision_score

    eligible = [i for i, row in enumerate(rows) if all(value is not None for value in row.values)]
    estimates = [None] * len(rows)
    if eligible:
        matrix = [(*rows[i].values, *survival.predict(rows[i].values)) for i in eligible]
        for i, probability in zip(eligible, estimator.predict_proba(matrix)[:, 1].tolist(), strict=True):
            estimates[i] = probability
    report = _summary(rows, estimates, threshold)
    labels = [bool(rows[i].labels_24h) for i in eligible]
    return {**report, "average_precision": float(average_precision_score(labels, [estimates[i] for i in eligible]))
            if any(labels) else None}


def _synthetic_test(root):
    import pandas as pd

    manifest = build_manifest(root, part_id="NP-04")
    history = read_readings(read_verified(root, manifest, "A08"), "A08", manifest.as_of)
    failures = read_failures(read_verified(root, manifest, "A09"), "A09", manifest.as_of)
    split = parse_time("2026-11-19T00:00:00+03:00")
    result = []
    for machine, rows in history.items():
        running = {row.time: row.measurements[0] for row in rows if row.state == "RUN"}
        features = _shared_load(pd.Series(running, dtype=float), min_periods=2, use_longer_window=True)
        known = {t: tuple(float(x) if pd.notna(x) else None for x in row)
                 for t, row in features.iterrows()}
        valid = _history_landmarks({machine: rows}, failures, warnings=False)
        result.extend(replace(row, values=known.get(row.time, (None, None, None)))
                      for row in valid if row.time >= split and row.time + HORIZON <= row.end)
    return result


def experiment(measurements, journal, synthetic_root, output, *, stage1="boosting"):
    import numpy as np

    signals = [name for name in measurements if name not in ("cycle_seconds", "completed_cycles")]
    synthetic_late = _synthetic_test(synthetic_root)
    report = {"stage1": stage1, "profiles": {}}
    for profile in ("real_channels", "shared_load"):
        shared = profile == "shared_load"
        rows, split, end, count, columns = _production_landmarks(measurements, journal, signals, shared_load=shared)
        survival, models, thresholds, late, fit_report = _fit_classifiers(rows, split, end, stage1=stage1)
        branch = {
            **fit_report, "split": split.isoformat(), "critical_events": count, "input_features": columns,
            "real_late": {name: _evaluate(late, survival, model, thresholds[name]) for name, model in models.items()},
            "real_late_with_early_alarm_limit": {
                name: _evaluate(late, survival, model, fit_report["selection"][name]["threshold_with_early_alarm_limit"])
                for name, model in models.items()
            },
        }
        if shared:
            branch["a08_late"] = {name: _evaluate(synthetic_late, survival, model, thresholds[name])
                                  for name, model in models.items()}
        best = fit_report["catboost_selected"]
        artifact = output / f"{profile}.cbm"
        models[best].save_model(str(artifact))
        (output / f"{profile}-survival.json").write_text(survival.model_dump_json() + "\n", encoding="utf-8")
        # Проверяем, что каскад из сохранённых файлов даёт те же прогнозы.
        loaded = _catboost(2, 100).load_model(str(artifact))
        decoder = type(survival)
        restored_survival = decoder.model_validate_json((output / f"{profile}-survival.json").read_bytes())
        eligible = [row for row in late if all(value is not None for value in row.values)]
        matrix = [(*row.values, *restored_survival.predict(row.values)) for row in eligible]
        np.testing.assert_allclose(loaded.predict_proba(matrix), models[best].predict_proba(matrix), atol=1e-12)
        report["profiles"][profile] = branch
    return report


def main():
    import pandas as pd

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--production", type=Path, required=True)
    parser.add_argument("--synthetic", type=Path, required=True)
    parser.add_argument("--prepared-windows", action="store_true")
    parser.add_argument("--stage1", choices=("boosting", "logistic"), default="boosting")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    root = args.production
    if args.prepared_windows:
        current, servo = (pd.read_csv(root / f"{name}-windows.csv", parse_dates=["timestamp"], index_col="timestamp")
                          for name in ("spindlemeter", "servometer"))
        measurements = current.join(servo, how="left")
    else:
        measurements, _, _ = load_signals(root / "spindlemeter.h5", servo_path=root / "servometer.h5")
    journal = pd.read_excel(root / "Events.xlsx", usecols=["start", "end", "group"])
    args.out.mkdir(parents=True, exist_ok=False)
    report = experiment(measurements, journal, args.synthetic, args.out, stage1=args.stage1)
    result = json.dumps(report, ensure_ascii=False, indent=2)
    (args.out / "report.json").write_text(result + "\n", encoding="utf-8")
    print(result)


if __name__ == "__main__":
    main()
