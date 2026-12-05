"""Хронологический эксперимент с моделями и краткой историей для агента 6."""
import argparse
from collections import defaultdict
import csv
from dataclasses import replace
from datetime import datetime, timedelta
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from uuid import uuid4
import warnings

from .agents import forecast
from .agents._forecast_data import CADENCE, HORIZON, WARNING, parse_time, read_failures, read_readings
from .contracts import ForecastInput, RunContext
from .intake import ManifestFile, build_manifest, dataset_digest, read_verified
from .runtime import RunFiles


MODES = {"RUN", "IDLE"}
SEEDS = (7, 19, 42, 73, 101)
FAMILIES = ("current", "delta3", "delta6", "delta3_6", "persistence")
BOOST_DEPTHS = (1, 2, 3, 4, 5)


def examples(history, failures):
    examples_by_time = {}
    for machine, rows in history.items():
        for row in rows:
            if (row.time + HORIZON > rows[-1].time or row.state == "FAILURE"
                    or any(event.active(row.time) for event in failures[machine])):
                continue
            event = min((item for item in failures[machine]
                         if row.time < item.start <= row.time + HORIZON),
                        key=lambda item: item.start, default=None)
            examples_by_time[machine, row.time] = event
    return examples_by_time


def normal_levels(history, failures, split):
    pool = {}
    margin = timedelta(hours=48)
    for machine, rows in history.items():
        for row in rows:
            if (row.state in MODES and row.time + margin < split
                    and row.warnings is not None and None not in row.measurements
                    and all(abs(row.time - event.start) > margin
                            for event in failures[machine] if event.start < split)):
                pool.setdefault((machine, row.state), []).append((*row.measurements[1:], row.warnings))
    levels = {}
    for group, rows in pool.items():
        mid = tuple(median(col) for col in zip(*rows, strict=True))
        spread = tuple(median(abs(x - center) for x in col)
                       for center, col in zip(mid, zip(*rows, strict=True), strict=True))
        levels[group] = (mid, spread)
    return levels


def same_mode_chain(row, by_time):
    chain = [row]
    if row.state not in MODES or None in row.measurements:
        return []
    for step in (1, 2):
        old = by_time.get(row.time - step * CADENCE)
        if old is None or old.state != row.state or None in old.measurements:
            break
        chain.append(old)
    return chain


def make_vectors(history, levels):
    vectors = {}
    for machine, rows in history.items():
        by_time = {row.time: row for row in rows}
        for row in rows:
            if row.warnings is None or None in row.measurements:
                continue
            current = (*row.measurements, row.warnings)
            chain = same_mode_chain(row, by_time)
            deltas = {}
            for step in (1, 2):
                if len(chain) > step:
                    deltas[step] = tuple(a - b for a, b in
                                         zip(row.measurements[1:], chain[step].measurements[1:], strict=True)) + (1,)
                else:
                    deltas[step] = (0, 0, 0)
            normal = levels.get((machine, row.state))
            count = 0
            if normal is not None:
                centers, deviations = normal
                limits = tuple(a + 3 * 1.4826 * b for a, b in zip(centers[:2], deviations[:2], strict=True))
                count = sum(all(x > limit for x, limit in zip(item.measurements[1:], limits, strict=True))
                            for item in chain)
            vectors[machine, row.time] = {
                "current": current, "delta3": current + deltas[1], "delta6": current + deltas[2],
                "delta3_6": current + deltas[1] + deltas[2],
                "persistence": current + (count, len(chain) if normal is not None else 0),
            }
    return vectors


def short_precursor(history, levels, events):
    return {machine: [
        replace(row, measurements=(row.measurements[0], *normal[0][:2]), warnings=int(normal[0][2]))
        if ((normal := levels.get((machine, row.state))) is not None
            and any(event.machine == machine and timedelta(hours=15) <= event.start - row.time
                    <= timedelta(hours=33) for event in events)) else row
        for row in rows
    ] for machine, rows in history.items()}


def heavy_load(history, failures, start, end):
    changed = []
    altered = {}
    for machine, rows in history.items():
        slots = set()
        run = {r.time for r in rows if r.state == "RUN" and None not in r.measurements}
        for first in rows:
            batch = [first.time + i * CADENCE for i in range(3)]
            if (first.time >= start and batch[-1] <= end
                    and all(t in run for t in batch)
                    and all(abs(t - event.start) > timedelta(hours=48)
                            for t in batch for event in failures[machine])):
                slots = set(batch)
                changed.append((machine, first.time.isoformat()))
                break
        altered[machine] = [
            replace(r, measurements=tuple(a + b for a, b in zip(r.measurements, (18, 6, 0.9), strict=True)))
            if r.time in slots else r for r in rows
        ]
    return altered, changed


def summarize(keys, labels, scores, *, threshold=0.5):
    leads = {}
    failures = set()
    alerts = {}
    tp = fp = fn = 0
    available = 0
    unavailable_positive = 0
    for (machine, time), label, score in zip(keys, labels, scores, strict=True):
        events = label if isinstance(label, tuple) else (label,) if label is not None else ()
        failures.update(event.id for event in events)
        positive = bool(events)
        available += score is not None
        unavailable_positive += score is None and positive
        alert = score is not None and score >= threshold
        tp += alert and positive
        fp += alert and not positive
        fn += not alert and positive
        if alert:
            alerts.setdefault(machine, []).append((time, positive))
            for event in events:
                lead = (event.start - time) / timedelta(hours=1)
                leads[event.id] = max(leads.get(event.id, 0), lead)
    false_series = 0
    for times in alerts.values():
        previously = None
        hit = False
        for time, real in times:
            if previously is not None and time - previously != CADENCE:
                false_series += not hit
                hit = False
            hit |= real
            previously = time
        false_series += not hit
    return {
        "f1": 2 * tp / max(1, 2 * tp + fp + fn), "tp": tp, "fp": fp, "fn": fn,
        "f1_on_estimated": 2 * tp / max(1, 2 * tp + fp + fn - unavailable_positive) if available else None,
        "false_series": false_series, "lead_hours": leads, "available_points": available,
        "eligible_points": len(keys), "coverage": available / len(keys) if keys else None,
        "detected_failures": len(leads),
        "failures": len(failures),
    }


def _csv_snapshot(columns, rows):
    stream = StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=columns)
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue().encode("utf-8")


def replay_runtime(manifest, history_bytes, events_bytes, keys, labels, *,
                   scenarios=("observed", "no_warning_count", "stale_6h"), predict=forecast.run):
    """Прогон той же когорты через интерфейс поставленного агента без переобучения."""
    if not keys:
        return {}
    by_time = defaultdict(list)
    for machine, moment in keys:
        by_time[moment].append(machine)
    late_start = min(by_time)
    source = csv.DictReader(StringIO(history_bytes.decode("utf-8-sig"), newline=""))
    rows = [(parse_time(row["timestamp"]), row) for row in source]
    without_warnings = _csv_snapshot(source.fieldnames, (
        {**row, WARNING: ""} if moment >= late_start and WARNING in row else row
        for moment, row in rows
    ))
    result = {}
    with TemporaryDirectory(prefix="agent6-runtime-") as target:
        root = Path(target)
        (root / "A09.csv").write_bytes(events_bytes)
        event_file = ManifestFile(path="A09.csv", sha256=sha256(events_bytes).hexdigest())
        for scenario in scenarios:
            scores = {}
            statuses = defaultdict(int)
            for moment, machines in sorted(by_time.items()):
                if scenario == "stale_6h":
                    oldest = moment - 2 * CADENCE
                    payload = _csv_snapshot(source.fieldnames, (row for time, row in rows if time <= oldest))
                else:
                    payload = without_warnings if scenario == "no_warning_count" else history_bytes
                (root / "A08.csv").write_bytes(payload)
                files = {"A08": ManifestFile(path="A08.csv", sha256=sha256(payload).hexdigest()),
                         "A09": event_file}
                version = dataset_digest(manifest.part_id, files)
                snapshot = manifest.model_copy(update={"as_of": moment, "files": files, "dataset_version": version})
                context = RunContext(run_id=uuid4(), part_id=manifest.part_id, revision="forecast-replay",
                                     as_of=moment, dataset_version=version)
                request = ForecastInput(context=context, history_file="A08", events_file="A09")
                output = predict(request, files=RunFiles(root, snapshot, root))
                for risk in output.risks:
                    if risk.machine_id in machines:
                        scores[risk.machine_id, moment] = risk.probability
                        statuses[risk.status] += 1
            result[scenario] = summarize(keys, labels, [scores[key] for key in keys],
                                         threshold=output.alert_threshold)
            result[scenario]["statuses"] = dict(statuses)
    return result


def factories():
    from sklearn.linear_model import LogisticRegression
    from sklearn.neural_network import MLPClassifier
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    for family in FAMILIES:
        yield "logit", family, None, make_pipeline(StandardScaler(), LogisticRegression(C=1))
        yield "hgb", family, None, _boosting(depth=2)
        for seed in SEEDS:
            yield "mlp", family, seed, make_pipeline(StandardScaler(), MLPClassifier(
                hidden_layer_sizes=(8,), solver="lbfgs", alpha=1, random_state=seed, max_iter=1000))
    for depth in BOOST_DEPTHS:
        if depth != 2:
            yield f"hgb_depth_{depth}", "current", None, _boosting(depth=depth)


def _boosting(depth):
    from sklearn.ensemble import HistGradientBoostingClassifier

    return HistGradientBoostingClassifier(
        max_depth=depth, max_iter=50, min_samples_leaf=20, early_stopping=False)


def temperature_vibration_lags(history):
    import numpy as np

    """Описательная связь приращений на наблюдаемой трёхчасовой сетке."""
    changes = {}
    for machine, rows in history.items():
        for before, after in zip(rows, rows[1:]):
            if (after.time - before.time == CADENCE and before.state == after.state
                    and after.state in MODES and None not in (*before.measurements, *after.measurements)):
                _, temp_before, vib_before = before.measurements
                _, temp_after, vib_after = after.measurements
                changes[machine, after.time, after.state] = (temp_after - temp_before, vib_after - vib_before)
    result = {}
    for steps in range(-4, 5):
        pairs = [(temp, changes[machine, time + steps * CADENCE, state][1])
                 for (machine, time, state), (temp, _) in changes.items()
                 if (machine, time + steps * CADENCE, state) in changes]
        correlation = float(np.corrcoef(np.array(pairs).T)[0, 1]) if len(pairs) > 1 else None
        result[str(3 * steps)] = {
            "paired_changes": len(pairs),
            "pearson": correlation if correlation is None or np.isfinite(correlation) else None,
        }
    return result


def experiment(root: Path, part: str):
    import numpy as np
    from sklearn.exceptions import ConvergenceWarning

    manifest = build_manifest(root, part_id=part)
    as_of = manifest.as_of
    history_bytes = read_verified(root, manifest, "A08")
    events_bytes = read_verified(root, manifest, "A09")
    history = read_readings(history_bytes, "A08", as_of)
    failures = read_failures(events_bytes, "A09", as_of)
    labels = examples(history, failures)
    report = {"dataset_version": manifest.dataset_version, "splits": {},
              "temperature_vibration_lags_hours": temperature_vibration_lags(history)}
    for name, first, last in [
        ("early1", "2026-10-19T00:00:00+03:00", "2026-10-29T00:00:00+03:00"),
        ("early2", "2026-10-29T00:00:00+03:00", "2026-11-08T00:00:00+03:00"),
        ("early3", "2026-11-08T00:00:00+03:00", "2026-11-19T00:00:00+03:00"),
        ("late", "2026-11-19T00:00:00+03:00", as_of.isoformat()),
    ]:
        start, end = parse_time(first), parse_time(last)
        late = sorted(key for key in labels if start <= key[1]
                      and (key[1] + HORIZON < end or (name == "late" and key[1] + HORIZON == end)))
        levels = normal_levels(history, failures, start)
        actual = make_vectors(history, levels)
        early = [key for key in labels if key[1] + HORIZON < start and key in actual]
        cases = {"observed": (actual, timedelta(0))}
        if name == "late":
            events = {labels[key] for key in late if labels[key] is not None}
            cases["short_precursor"] = (make_vectors(short_precursor(history, levels, events), levels), timedelta(0))
            cases["stale_6h"] = (actual, 2 * CADENCE)
            hard, changed = heavy_load(history, failures, start, end - HORIZON)
            cases["high_load"] = (make_vectors(hard, levels), timedelta(0))
            report["artificial_high_load_periods"] = changed
            report["runtime_replay"] = replay_runtime(
                manifest, history_bytes, events_bytes, late, [labels[key] for key in late])
            for hours in (3, 6):
                family = f"delta{hours}"
                report[f"{family}_available"] = {
                    "all": sum(actual[key][family][-1] for key in late if key in actual),
                    "positive": sum(actual[key][family][-1] for key in late
                                    if key in actual and labels[key] is not None),
                }
        results = report["splits"][name] = {
            "training_points": len(early), "validation_points": len(late), "models": []
        }
        for model_name, family, seed, model in factories():
            with warnings.catch_warnings(record=True) as recorded:
                warnings.simplefilter("always", ConvergenceWarning)
                model.fit(np.array([actual[k][family] for k in early]), [labels[k] is not None for k in early])
            scores = {}
            for case, (vectors, lag) in cases.items():
                available = [(idx, (machine, time - lag)) for idx, (machine, time) in enumerate(late)
                             if (machine, time - lag) in vectors]
                estimates = [None] * len(late)
                if available:
                    vector = np.array([vectors[key][family] for _, key in available])
                    for (idx, _), score in zip(available, model.predict_proba(vector)[:, 1], strict=True):
                        estimates[idx] = float(score)
                scores[case] = summarize(late, [labels[key] for key in late], estimates)
            results["models"].append({
                "model": model_name, "features": family, "seed": seed,
                "convergence_warnings": sum(isinstance(w.message, ConvergenceWarning) for w in recorded),
                "cases": scores,
            })
    return report


def main():
    from threadpoolctl import threadpool_limits

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--part", default="NP-04")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    with threadpool_limits(limits=1):
        result = experiment(args.data, args.part)
    with args.out.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    print(args.out)


if __name__ == "__main__":
    main()
