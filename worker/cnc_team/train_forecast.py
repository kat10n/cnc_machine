"""Воспроизводимое обучение поставляемого CPU-прогнозатора по учебному комплекту."""
import argparse
from datetime import datetime, timedelta
import json
from pathlib import Path

from .agents._forecast_data import HORIZON, parse_time, read_failures, read_readings
from .agents.forecast import Logit, ModelArtifact
from .contracts import ForecastMetrics
from .intake import build_manifest, read_verified


def _fit(x, y) -> Logit:
    import numpy as np

    means = x.mean(axis=0)
    scales = x.std(axis=0)
    scales[scales == 0] = 1
    design = np.column_stack((np.ones(len(x)), (x - means) / scales))
    weights = np.zeros(design.shape[1])
    penalty = np.eye(len(weights))
    penalty[0, 0] = 0

    def loss(w):
        z = design @ w
        return np.sum(np.logaddexp(0, z) - y * z) + w @ penalty @ w / 2

    for _ in range(80):
        z = design @ weights
        p = np.exp(-np.logaddexp(0, -z))
        gradient = design.T @ (p - y) + penalty @ weights
        if np.abs(gradient).max() < 1e-8:
            return Logit(means=means.tolist(), scales=scales.tolist(),
                         weights=weights[1:].tolist(), intercept=weights[0])
        hessian = design.T @ (design * (p * (1 - p))[:, None]) + penalty
        step = np.linalg.solve(hessian, gradient)
        previous = loss(weights)
        for backtrack in range(20):
            candidate = weights - step * 0.5 ** backtrack
            if loss(candidate) <= previous + 1e-12:
                weights = candidate
                break
    raise ValueError("Обучение L2-регрессии не сошлось.")


def train(root: Path, part: str, split: datetime) -> tuple[ModelArtifact, dict]:
    import numpy as np

    manifest = build_manifest(root, part_id=part)
    cutoff = manifest.as_of
    if split >= cutoff:
        raise ValueError("Граница обучения должна быть раньше учебного момента прогноза.")
    history = read_readings(read_verified(root, manifest, "A08"), "A08", cutoff)
    events = read_failures(read_verified(root, manifest, "A09"), "A09", cutoff)
    early, late = [], []
    for machine, series in history.items():
        if not series:
            continue
        for row in series:
            end = row.time + HORIZON
            if end > series[-1].time or row.state == "FAILURE" or any(
                    event.active(row.time) for event in events[machine]):
                continue
            future = min((event for event in events[machine] if row.time < event.start <= end),
                         key=lambda event: event.start, default=None)
            if end < split:
                early.append((row, future))
            elif row.time >= split:
                late.append((row, future))

    threshold = 0.5

    def fit_and_measure(include_warnings: bool):
        def examples(items):
            for row, event in items:
                if any(value is None for value in row.measurements):
                    continue
                if include_warnings and row.warnings is None:
                    continue
                values = (*row.measurements, row.warnings) if include_warnings else row.measurements
                yield row.time, values, event

        training = list(examples(early))
        validation = list(examples(late))
        targets = np.array([event is not None for _, _, event in training], dtype=float)
        if len(set(targets)) != 2 or not any(event is not None for _, _, event in validation):
            raise ValueError("Для обучения и поздней проверки нужны известные окна с отказами.")
        model = _fit(np.array([values for _, values, _ in training]), targets)
        tp = fp = fn = 0
        leads = {}
        for time, values, event in validation:
            predicted = model.score(values) >= threshold
            tp += predicted and event is not None
            fp += predicted and event is None
            fn += not predicted and event is not None
            if predicted and event is not None:
                lead = (event.start - time) / timedelta(hours=1)
                leads[event.id] = max(leads.get(event.id, 0), lead)
        metrics = ForecastMetrics(
            metric=f"F1 по точкам при пороге {threshold:g}" + ("" if include_warnings else ", без счётчика"),
            value=2 * tp / (2 * tp + fp + fn), training_rows=len(training), validation_rows=len(validation),
            validation_start=min(time for time, _, _ in validation),
            validation_end=max(time for time, _, _ in validation),
        )
        report = {"f1": metrics.value, "tp": tp, "fp": fp, "fn": fn,
                  "lead_hours_by_failure": leads,
                  "validation_failures": len({event.id for _, _, event in validation if event is not None})}
        return model, metrics, report

    primary, metrics, report = fit_and_measure(True)
    physical, physical_metrics, physical_report = fit_and_measure(False)
    artifact = ModelArtifact(training_cutoff=split, evaluated_through=cutoff, threshold=threshold,
                             training_sources={name: manifest.files[name].sha256 for name in ("A08", "A09")},
                             primary=primary, physical_only=physical, metrics=metrics,
                             physical_metrics=physical_metrics)
    return artifact, {"primary": report, "physical_only": physical_report}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--part", required=True)
    parser.add_argument("--split", type=parse_time, required=True)
    parser.add_argument("--out", type=Path, required=True, help="Новый JSON-файл модели.")
    args = parser.parse_args()
    artifact, report = train(args.data, args.part, args.split)
    with args.out.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(artifact.model_dump_json(indent=2) + "\n")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
