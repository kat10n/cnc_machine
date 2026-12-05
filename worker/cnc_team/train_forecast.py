"""Воспроизводимое обучение поставляемого CPU-прогнозатора по учебному комплекту."""
import argparse
from datetime import datetime, timedelta
from hashlib import sha256
import json
from pathlib import Path
from statistics import mean

from .agents._forecast_data import HORIZON, parse_time, read_failures, read_readings
from .agents.forecast import BoostedTrees, ModelArtifact
from .contracts import ForecastMetrics
from .intake import build_manifest, read_verified


DEPTHS = (1, 2, 3, 4, 5)
DEFAULT_DEPTH = 2
ALERT_THRESHOLD = 0.5


def _new_booster(depth, training_rows):
    from sklearn.ensemble import HistGradientBoostingClassifier

    return HistGradientBoostingClassifier(
        max_depth=depth, max_iter=50, min_samples_leaf=max(2, min(20, training_rows // 10)),
        early_stopping=False, random_state=0,
    )


def _validation_folds(examples, split):
    start = min(item[0] for item in examples)
    span = split - start
    boundaries = [start + span * fraction for fraction in (0.4, 0.6, 0.8, 1)]
    folds = []
    for left, right in zip(boundaries, boundaries[1:]):
        train = [item for item in examples if item[0] + HORIZON < left]
        validation = [item for item in examples if left <= item[0] and item[0] + HORIZON < right]
        training_events = {event for _, _, event in train if event is not None}
        valid_labels = {event is not None for _, _, event in validation}
        if len(training_events) >= 2 and any(event is None for _, _, event in train) and len(valid_labels) == 2:
            folds.append((train, validation))
    return folds


def _select_depth(examples, split, max_depth, *, depths=DEPTHS, rank_by_precision=False):
    import numpy as np
    from sklearn.metrics import average_precision_score, f1_score
    from threadpoolctl import threadpool_limits

    if max_depth is not None:
        if max_depth < 1:
            raise ValueError("Глубина должна быть положительной.")
        return max_depth, {"method": "fixed", "folds": 0, "mean_f1": {}}
    folds = _validation_folds(examples, split)
    if len(folds) < 2:
        return DEFAULT_DEPTH, {"method": "fallback_insufficient_folds", "folds": len(folds), "mean_f1": {}}

    scores = {depth: [] for depth in depths}
    with threadpool_limits(limits=1):
        for train, validation in folds:
            x_train, y_train = _arrays(np, train)
            x_val, y_val = _arrays(np, validation)
            for depth in depths:
                classifier = _new_booster(depth, len(train)).fit(x_train, y_train)
                estimates = classifier.predict_proba(x_val)[:, 1]
                score = (average_precision_score(y_val, estimates) if rank_by_precision else
                         f1_score(y_val, estimates >= ALERT_THRESHOLD, zero_division=0))
                scores[depth].append(float(score))
    averages = {depth: mean(values) for depth, values in scores.items()}
    selected = max(depths, key=lambda depth: (averages[depth], -depth))
    score_name = "mean_average_precision" if rank_by_precision else "mean_f1"
    return selected, {"method": "temporal", "folds": len(folds), score_name: averages}


def _arrays(np, examples):
    return np.array([values for _, values, _ in examples]), np.array([event is not None for _, _, event in examples])


def _export_boosting(model) -> BoostedTrees:
    # Структура числовых деревьев проверена для scikit-learn 1.7.2.
    trees = []
    for (tree,) in model._predictors:
        trees.append(tuple(float(node["value"]) if node["is_leaf"] else (
            int(node["feature_idx"]), float(node["num_threshold"]), int(node["left"]), int(node["right"]),
        ) for node in tree.nodes))
    return BoostedTrees(feature_count=model.n_features_in_,
                        initial_logit=float(model._baseline_prediction.item()), trees=tuple(trees))


def train(root: Path, part: str, split: datetime | None, *, max_depth: int | None = None) -> tuple[ModelArtifact, dict]:
    manifest = build_manifest(root, part_id=part)
    return train_csv(read_verified(root, manifest, "A08"), read_verified(root, manifest, "A09"),
                     split, cutoff=manifest.as_of, max_depth=max_depth)


def train_csv(history_csv: bytes, events_csv: bytes, split: datetime | None, *,
              cutoff: datetime | None = None, max_depth: int | None = None) -> tuple[ModelArtifact, dict]:
    import numpy as np
    from threadpoolctl import threadpool_limits

    history = read_readings(history_csv, "A08", cutoff, all_machines=True)
    starts = [series[0].time for series in history.values() if series]
    ends = [series[-1].time for series in history.values() if series]
    if not ends:
        raise ValueError("В истории нет доступных показаний.")
    if cutoff is None:
        cutoff = max(ends)
    if split is None:
        start, end = min(starts), max(ends)
        split = start + (end - start) * 0.8
    if split >= cutoff:
        raise ValueError("Граница обучения должна быть раньше конца истории.")
    events = read_failures(events_csv, "A09", cutoff, all_machines=True)
    early, late = [], []
    for machine, series in history.items():
        if not series:
            continue
        machine_failures = events.get(machine, ())
        for row in series:
            end = row.time + HORIZON
            if end > series[-1].time or row.state == "FAILURE" or any(
                    event.active(row.time) for event in machine_failures):
                continue
            future = min((event for event in machine_failures if row.time < event.start <= end),
                         key=lambda event: event.start, default=None)
            if end < split:
                early.append((row, future))
            elif row.time >= split:
                late.append((row, future))

    def examples(items, include_warnings):
        for row, event in items:
            if any(value is None for value in row.measurements) or (include_warnings and row.warnings is None):
                continue
            values = (*row.measurements, row.warnings) if include_warnings else row.measurements
            yield row.time, values, event

    def fit_and_measure(include_warnings, depth):
        training = list(examples(early, include_warnings))
        validation = list(examples(late, include_warnings))
        matrix, targets = _arrays(np, training)
        if len(set(targets)) != 2:
            if include_warnings:
                return None, None, {"reason": "Недостаточно размеченных примеров со счётчиком.",
                                    "validation_points": 0, "eligible_validation_points": len(late)}
            raise ValueError("Для новой модели нужны размеченные окна обоих классов. Используйте проверенный артефакт.")
        classifier = _new_booster(depth, len(training))
        check = np.array([values for _, values, _ in training + validation])
        with threadpool_limits(limits=1):
            classifier.fit(matrix, targets)
            expected = classifier.predict_proba(check)[:, 1]
        model = _export_boosting(classifier)
        np.testing.assert_allclose([model.score(tuple(row)) for row in check], expected, rtol=0, atol=1e-12)
        tp = fp = fn = 0
        leads = {}
        for time, values, event in validation:
            predicted = model.score(values) >= ALERT_THRESHOLD
            tp += predicted and event is not None
            fp += predicted and event is None
            fn += not predicted and event is not None
            if predicted and event is not None:
                lead = (event.start - time) / timedelta(hours=1)
                leads[event.id] = max(leads.get(event.id, 0), lead)
        failures = len({event for _, _, event in validation if event is not None})
        metrics = None
        if failures and any(event is None for _, _, event in validation):
            metrics = ForecastMetrics(
                metric=f"F1 по точкам при пороге {ALERT_THRESHOLD:g}" + ("" if include_warnings else ", без счётчика"),
                value=2 * tp / (2 * tp + fp + fn), training_rows=len(training), validation_rows=len(validation),
                validation_start=min(time for time, _, _ in validation),
                validation_end=max(time for time, _, _ in validation),
            )
        report = {"f1": metrics.value if metrics else None, "tp": tp, "fp": fp, "fn": fn,
                  "training_points": len(training), "validation_points": len(validation),
                  "eligible_validation_points": len(late),
                  "eligible_validation_failures": len({event for _, event in late if event is not None}),
                  "lead_hours_by_failure": leads,
                  "validation_failures": failures}
        return model, metrics, report

    physical_examples = list(examples(early, False))
    if len({event is not None for _, _, event in physical_examples}) != 2:
        raise ValueError("Для новой модели нужны размеченные окна обоих классов. Используйте проверенный артефакт.")
    with_warnings = list(examples(early, True))
    selection_examples = with_warnings if len({event is not None for _, _, event in with_warnings}) == 2 else physical_examples
    depth, selection = _select_depth(selection_examples, split, max_depth)
    primary, metrics, report = fit_and_measure(True, depth)
    physical, physical_metrics, physical_report = fit_and_measure(False, depth)
    artifact = ModelArtifact(algorithm="hist-gradient-boosting", max_depth=depth,
                             training_cutoff=split, evaluated_through=cutoff, threshold=ALERT_THRESHOLD,
                             training_sources={"A08": sha256(history_csv).hexdigest(),
                                               "A09": sha256(events_csv).hexdigest()},
                             primary=primary, physical_only=physical, metrics=metrics,
                             physical_metrics=physical_metrics, depth_selection=selection)
    return artifact, {"max_depth": depth, "depth_selection": selection, "split": split.isoformat(),
                      "primary": report, "physical_only": physical_report}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--data", type=Path, help="Каталог полного комплекта.")
    source.add_argument("--telemetry", type=Path, help="Отдельный CSV телеметрии по схеме A08.")
    parser.add_argument("--part", help="Идентификатор детали при обучении по комплекту.")
    parser.add_argument("--events", type=Path, help="CSV размеченных отказов по схеме A09.")
    parser.add_argument("--split", type=parse_time, help="Граница обучения. По умолчанию 80 %% интервала истории.")
    parser.add_argument("--max-depth", type=int, help="Фиксированная глубина. По умолчанию выбор из 1–5 по времени.")
    parser.add_argument("--out", type=Path, required=True, help="Новый JSON-файл модели.")
    args = parser.parse_args()
    if args.data:
        if not args.part or args.events:
            parser.error("При --data укажите --part. Журнал будет взят из комплекта.")
        artifact, report = train(args.data, args.part, args.split, max_depth=args.max_depth)
    else:
        if not args.events or args.part:
            parser.error("При --telemetry укажите --events.")
        artifact, report = train_csv(args.telemetry.read_bytes(), args.events.read_bytes(),
                                     args.split, max_depth=args.max_depth)
    with args.out.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(artifact.model_dump_json() + "\n")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
