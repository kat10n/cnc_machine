"""Обучение и временная проверка двухэтапного прогноза отказа на 24 часа."""
import argparse
from bisect import bisect_right
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import partial
from pathlib import Path
import json

from .agents._forecast_data import Failure, HORIZON, parse_time, read_failures, read_readings
from .agents._forecast_survival import HOURS, DiscreteSurvival
from .agents.forecast import BoostedSurvival, CascadeArtifact, CascadeModel, run
from .contracts import ForecastMetrics
from .evaluate_forecast import examples, replay_runtime, summarize
from .intake import build_manifest, read_verified
from .train_forecast import DEPTHS, _export_boosting, _new_booster


MAX_FOLLOWUP = timedelta(hours=HOURS[-1])
HOUR = timedelta(hours=1)
THRESHOLDS = (0.1, 0.15, 0.2, 0.25, 0.3, 0.4, 0.5, 0.6, 0.7)


@dataclass(frozen=True)
class Landmark:
    machine: str
    time: datetime
    end: datetime
    values: tuple[float | None, ...]
    upcoming: tuple[Failure, ...]

    @property
    def labels_24h(self):
        return tuple(event for event in self.upcoming if event.start <= self.time + HORIZON)

    def outcome(self, cutoff):
        observed_through = min(self.end, cutoff, self.time + MAX_FOLLOWUP)
        event = self.upcoming[0] if self.upcoming else None
        if event is not None and self.time < event.start <= observed_through:
            return (event.start - self.time) / HOUR, event
        return (observed_through - self.time) / HOUR, None


def _history_landmarks(history, failures, *, warnings):
    result = []
    for machine, series in history.items():
        events = sorted(failures[machine], key=lambda event: event.start)
        starts = [event.start for event in events]
        for row in series:
            if row.state == "FAILURE" or any(event.active(row.time) for event in events):
                continue
            first = bisect_right(starts, row.time)
            last = bisect_right(starts, row.time + MAX_FOLLOWUP)
            values = (*row.measurements, row.warnings) if warnings else row.measurements
            result.append(Landmark(machine, row.time, series[-1].time, values,
                                   tuple(events[first:last])))
    return result


def _observed_intervals(hours, event):
    previous = 0
    for index, boundary in enumerate(HOURS):
        if event is not None and previous < hours <= boundary:
            yield index, 1
            break
        if hours < boundary:
            break
        yield index, 0
        previous = boundary


def _fit_survival_candidate(rows, cutoff, *, method, depth=2):
    import numpy as np

    values, row_ids, intervals, targets = [], [], [], []
    event_ids = set()
    censored = partial_censoring = 0
    for row in rows:
        hours, event = row.outcome(cutoff)
        outcomes = list(_observed_intervals(hours, event))
        if not outcomes:
            continue
        if event is not None:
            event_ids.add(event)
        else:
            censored += 1
            partial_censoring += hours < HOURS[-1]
        for interval, label in outcomes:
            row_ids.append(len(values))
            intervals.append(interval)
            targets.append(label)
        values.append(row.values)
    if len(event_ids) < 2 or len(set(targets)) != 2:
        raise ValueError("Для модели времени нужны как минимум два отдельных известных отказа.")
    counts = {"method": method, "landmarks": len(values), "intervals": len(targets), "episodes": len(event_ids),
              "censored": censored, "partially_censored": partial_censoring}
    if method == "boosting":
        matrix = np.column_stack((np.asarray(values)[row_ids], np.asarray(HOURS)[intervals]))
        classifier = _new_booster(depth, len(values)).fit(matrix, targets)
        return BoostedSurvival(hazard=_export_boosting(classifier)), {**counts, "max_depth": depth}

    from sklearn.linear_model import LogisticRegression
    from sklearn.preprocessing import StandardScaler

    scales = StandardScaler().fit(values)
    features = scales.transform(values)[row_ids]
    matrix = np.column_stack((features, np.eye(len(HOURS))[intervals]))
    classifier = LogisticRegression(C=1, max_iter=500).fit(matrix, targets)
    weights = classifier.coef_[0][:features.shape[1]] / scales.scale_
    intercept = classifier.intercept_[0] - weights @ scales.mean_
    survival = DiscreteSurvival(weights=tuple(weights),
                                interval_logits=tuple(intercept + classifier.coef_[0][len(weights):]))
    return survival, counts


def _fit_survival(rows, cutoff, *, method):
    if method == "logistic":
        return _fit_survival_candidate(rows, cutoff, method=method)
    start = min(row.time for row in rows)
    bounds = [start + (cutoff - start) * ratio for ratio in (0.50, 0.75, 1)]
    errors = {depth: [] for depth in DEPTHS}
    for left, right in zip(bounds, bounds[1:]):
        train = [row for row in rows if row.time + MAX_FOLLOWUP < left]
        if len({row.outcome(left)[1] for row in train} - {None}) < 2:
            continue
        validation = []
        for row in _complete(rows, left, right, gap=MAX_FOLLOWUP):
            hours, event = row.outcome(right)
            if event is not None or hours == HOURS[-1]:
                validation.append((row.values, hours))
        if not validation:
            continue
        for depth in DEPTHS:
            model, _ = _fit_survival_candidate(train, left, method=method, depth=depth)
            errors[depth].extend(abs(model.predict(values)[0] - hours) for values, hours in validation)
    early_mae = {depth: sum(error) / len(error) for depth, error in errors.items() if error}
    selected = min(early_mae, key=lambda depth: (early_mae[depth], depth)) if early_mae else 2
    model, counts = _fit_survival_candidate(rows, cutoff, method=method, depth=selected)
    return model, {**counts, "depth_validation_points": len(errors[selected]), "early_capped_mae_by_depth": early_mae}


def _complete(rows, start, stop, *, gap):
    return [row for row in rows if start <= row.time and row.time + gap < stop
            and row.time + HORIZON <= row.end]


def _threshold(labels, scores):
    from sklearn.metrics import f1_score
    import numpy as np

    estimates = np.asarray(scores)
    return max(THRESHOLDS, key=lambda cut: (f1_score(labels, estimates >= cut, zero_division=0), cut))


def _summary(rows, scores, threshold):
    return {"threshold": threshold, **summarize([(row.machine, row.time) for row in rows],
                                               [row.labels_24h for row in rows], scores, threshold=threshold)}


def _stage2_blocks(usable, split, method):
    start = min(row.time for row in usable)
    boundaries = [start + (split - start) * ratio for ratio in (0.35, 0.50, 0.65, 0.80, 1)]
    for left, right in zip(boundaries, boundaries[1:]):
        train = [row for row in usable if row.time + MAX_FOLLOWUP < left]
        validation = _complete(usable, left, right, gap=MAX_FOLLOWUP)
        training_episodes = {row.outcome(left)[1] for row in train} - {None}
        validation_episodes = {row.outcome(right)[1] for row in validation} - {None}
        if not validation or len(training_episodes) < 2:
            continue
        assert training_episodes.isdisjoint(validation_episodes)
        survival, counts = _fit_survival(train, left, method=method)
        predictions = [survival.predict(row.values) for row in validation]
        metadata = {"start": left.isoformat(), "end": right.isoformat(), "survival_train": counts,
                    "oof_landmarks": len(validation),
                    "oof_episodes_24h": len({event for row in validation for event in row.labels_24h}),
                    "oof_episodes_72h": len(validation_episodes)}
        yield validation, predictions, metadata


def fit_profile(rows, split, test_end, *, method="boosting", fallback_threshold=None):
    """Подбор на ранних блоках и прогнозы на одном отложенном периоде."""
    from threadpoolctl import threadpool_limits

    usable = [row for row in rows if all(value is not None for value in row.values)]
    oof, advanced, labels, stages = [], [], [], []
    validation_scores = {"plain": [], "cascade": [], "direct": []}
    validation_labels = []
    with threadpool_limits(limits=1):
        for validation, survival_features, metadata in _stage2_blocks(usable, split, method):
            test_values = [row.values for row in validation]
            test_labels = [bool(row.labels_24h) for row in validation]
            augmented = [(*values, *features) for values, features in zip(test_values, survival_features, strict=True)]
            if len(set(labels)) == 2:
                for name, training, testing in (("plain", [row.values for row in oof], test_values),
                                                 ("cascade", advanced, augmented)):
                    model = _new_booster(2, len(training)).fit(training, labels)
                    validation_scores[name].extend(model.predict_proba(testing)[:, 1])
                validation_scores["direct"].extend(risk for _, risk in survival_features)
                validation_labels.extend(test_labels)
            oof.extend(validation)
            advanced.extend(augmented)
            labels.extend(test_labels)
            stages.append(metadata)
        if len(set(labels)) != 2 or len(set(validation_labels)) != 2:
            raise ValueError("Для каскада не хватает ранних временных блоков с обоими классами.")
        thresholds = {name: _threshold(validation_labels, scores) for name, scores in validation_scores.items()}
        if fallback_threshold is not None:
            thresholds["cascade"] = fallback_threshold
        final_survival, counts = _fit_survival([row for row in usable if row.time + MAX_FOLLOWUP < split], split,
                                               method=method)
        plain = _export_boosting(_new_booster(2, len(oof)).fit([row.values for row in oof], labels))
        classifier = _export_boosting(_new_booster(2, len(oof)).fit(advanced, labels))
    model = CascadeModel(survival=final_survival, classifier=classifier)
    late = [row for row in rows if split <= row.time and row.time + HORIZON <= min(test_end, row.end)]
    scores = {"plain": [], "cascade": [], "direct": []}
    capped_errors, baseline_errors = [], []
    for row in late:
        if any(value is None for value in row.values):
            for estimates in scores.values():
                estimates.append(None)
            continue
        hours, direct = final_survival.predict(row.values)
        scores["cascade"].append(classifier.score((*row.values, hours, direct)))
        scores["plain"].append(plain.score(row.values))
        scores["direct"].append(direct)
        observed, event = row.outcome(test_end)
        if event is not None or observed == HOURS[-1]:
            capped_errors.append(abs(observed - hours))
            baseline_errors.append(HOURS[-1] - observed)
    report = {
        "stage1_train": counts, "stage2_train_points": len(oof),
        "stage2_train_episodes": len({event for row in oof for event in row.labels_24h}), "oof_blocks": stages,
        "threshold_validation_points": len(validation_labels),
        "capped_hours_mae": sum(capped_errors) / len(capped_errors) if capped_errors else None,
        "capped_hours_naive_mae": sum(baseline_errors) / len(baseline_errors) if baseline_errors else None,
        "capped_hours_evaluated": len(capped_errors),
        "models": {name: _summary(late, estimates, thresholds[name]) for name, estimates in scores.items()},
    }
    return model, late, report


def train(root, part, split, output, *, method="boosting"):
    manifest = build_manifest(root, part_id=part)
    cutoff = manifest.as_of
    telemetry, journal = (read_verified(root, manifest, file) for file in ("A08", "A09"))
    history, failures = read_readings(telemetry, "A08", cutoff), read_failures(journal, "A09", cutoff)
    primary, late, primary_report = fit_profile(_history_landmarks(history, failures, warnings=True), split, cutoff,
                                               method=method)
    threshold = primary_report["models"]["cascade"]["threshold"]
    fallback, _, fallback_report = fit_profile(_history_landmarks(history, failures, warnings=False), split, cutoff,
                                              method=method, fallback_threshold=threshold)
    keys = [(row.machine, row.time) for row in late]
    labels = [row.labels_24h for row in late]
    baseline_keys = {key for key in examples(history, failures) if key[1] >= split}
    if set(keys) != baseline_keys or not late:
        raise ValueError("Поздняя выборка каскада расходится с когортой U08–U09.")

    def metrics(report):
        stats = report["models"]["cascade"]
        return ForecastMetrics(metric=f"F1 каскада по точкам при пороге {threshold:g}",
                               value=stats["f1"], training_rows=report["stage2_train_points"],
                               validation_rows=stats["eligible_points"], validation_start=min(t for _, t in keys),
                               validation_end=max(t for _, t in keys))

    artifact = CascadeArtifact(training_cutoff=split, evaluated_through=cutoff, threshold=threshold,
                               training_sources={name: manifest.files[name].sha256 for name in ("A08", "A09")},
                               primary=primary, physical_only=fallback, metrics=metrics(primary_report),
                               physical_metrics=metrics(fallback_report))
    packaged = Path(__file__).parent / "agents" / "forecast_model.json"
    output.mkdir(parents=True, exist_ok=False)
    artifact_path = output / "model.json"
    artifact_path.write_text(artifact.model_dump_json() + "\n", encoding="utf-8")
    runtime = replay_runtime(manifest, telemetry, journal, keys, labels,
                             predict=partial(run, artifact_path=str(artifact_path.resolve())))
    baseline = replay_runtime(manifest, telemetry, journal, keys, labels, scenarios=("observed",),
                              predict=partial(run, artifact_path=str(packaged)))
    assert runtime["observed"]["f1"] == primary_report["models"]["cascade"]["f1"]
    assert runtime["no_warning_count"]["f1"] == fallback_report["models"]["cascade"]["f1"]
    return {"split": split.isoformat(), "as_of": cutoff.isoformat(), "base_runtime": baseline["observed"],
            "cascade_runtime": runtime, "primary": primary_report, "physical_only": fallback_report}


def _production_landmarks(measurements, journal, signals, *, shared_load=False):
    import pandas as pd

    from .evaluate_production_forecast import production_grid

    start, end = measurements.index.min(), measurements.index.max()
    split = start + 0.8 * (end - start)
    journal = journal.sort_values("start")
    events = [Failure(str(idx), "CNC", event.start, event.end) for idx, event in journal.iterrows()
              if event["group"] == 1]
    starts = [event.start for event in events]
    grid = production_grid(measurements, journal)
    if shared_load:
        from .evaluate_production_history import _shared_load

        data = _shared_load(measurements["abs_current_mean"], min_periods=2, use_longer_window=True)
    else:
        recent = measurements[signals].rolling("24h", closed="left", min_periods=4).median()
        deviations = (measurements[signals] - recent).fillna(0).add_suffix("_vs_previous_24h")
        data = measurements.join(deviations)
        deltas = [column for column in data.columns if column.endswith(("_delta", "_vs_previous_24h"))]
        data[deltas] = data[deltas].fillna(0)
    rows = []
    for time, row in data.reindex(grid).iterrows():
        first = bisect_right(starts, time)
        last = bisect_right(starts, time + MAX_FOLLOWUP)
        values = tuple(float(value) if pd.notna(value) else None for value in row.values)
        rows.append(Landmark("CNC", time.to_pydatetime(), end.to_pydatetime(), values,
                             tuple(events[first:last])))
    return rows, split.to_pydatetime(), end.to_pydatetime(), len(events), list(data.columns)


def production_experiment(measurements, journal, signals, *, method="boosting"):
    rows, split, end, event_count, columns = _production_landmarks(measurements, journal, signals)
    _, _, report = fit_profile(rows, split, end, method=method)
    return {"split": split.isoformat(), "as_of": end.isoformat(), "critical_events_in_journal": event_count,
            "feature_names": columns, **report}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--data", type=Path)
    source.add_argument("--production", type=Path, help="Каталог HDF5 и Events.xlsx из ALLDATA 2023.")
    parser.add_argument("--part", default="NP-04")
    parser.add_argument("--split", type=parse_time, default=parse_time("2026-11-19T00:00:00+03:00"))
    parser.add_argument("--stage1", choices=("boosting", "logistic"), default="boosting",
                        help="Модель риска интервала. По умолчанию бустинг.")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.production:
        import pandas as pd

        from .evaluate_production_forecast import load_signals

        root = args.production
        measurements, _, signals = load_signals(root / "spindlemeter.h5", servo_path=root / "servometer.h5")
        journal = pd.read_excel(root / "Events.xlsx", usecols=["start", "end", "group"])
        report = production_experiment(measurements, journal, signals, method=args.stage1)
        args.out.mkdir(parents=True, exist_ok=False)
    else:
        report = train(args.data, args.part, args.split, args.out, method=args.stage1)
    result = json.dumps(report, ensure_ascii=False, indent=2)
    (args.out / "report.json").write_text(result + "\n", encoding="utf-8")
    print(result)


if __name__ == "__main__":
    main()
