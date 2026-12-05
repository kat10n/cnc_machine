"""Сопоставление трёх датчиков A08 и Hurco. Без журнала отказов проверяем только входы."""
import argparse
from collections import defaultdict
import csv
from importlib.resources import as_file, files as package_files
from math import isfinite
import json
from pathlib import Path
from statistics import median, quantiles

from .agents._forecast_data import HORIZON, PHYSICAL, parse_time, read_readings
from .agents.forecast import _load_model
from .intake import build_manifest, read_verified


HURCO_COLUMNS = ("S_Axis_Load", "smtemp", "smvrms")
WINDOW_SECONDS = 60


def _hurco_windows(path):
    windows = defaultdict(list)
    counts = defaultdict(int)
    start, end = None, None
    active_rows = []
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = csv.DictReader(stream)
        required = {"time", "Execution", "Spindle_Speed", *HURCO_COLUMNS}
        if not required.issubset(rows.fieldnames or ()):
            raise ValueError(f"В {path.name} нет полного набора показаний шпинделя.")
        for row in rows:
            try:
                time = float(row["time"])
                rpm = float(row["Spindle_Speed"])
                values = tuple(float(row[name]) for name in HURCO_COLUMNS)
            except (ValueError, TypeError):
                continue
            if not all(isfinite(value) for value in (time, rpm, *values)):
                continue
            start = time if start is None else min(start, time)
            end = time if end is None else max(end, time)
            slot = int(time // WINDOW_SECONDS)
            counts[slot] += 1
            if row["Execution"] == "ACTIVE" and rpm >= 200:
                active_rows.append(values)
                windows[slot].append(values)
    if start is None or end is None:
        raise ValueError(f"В {path.name} нет числовых наблюдений.")
    medians = [tuple(median(column) for column in zip(*values, strict=True))
               for slot, values in sorted(windows.items())
               if start <= slot * WINDOW_SECONDS and (slot + 1) * WINDOW_SECONDS <= end
               and len(values) >= max(20, counts[slot] / 2)]
    return medians, active_rows, {"file": path.name, "duration_seconds": end - start,
                                  "active_rows": len(active_rows), "complete_minute_windows": len(medians)}


def experiment(root, paths):
    manifest = build_manifest(root, part_id="NP-04")
    history = read_readings(read_verified(root, manifest, "A08"), "A08", manifest.as_of)
    split = parse_time("2026-11-19T00:00:00+03:00")
    training = [row.measurements for rows in history.values() for row in rows
                if row.state == "RUN" and row.time + HORIZON < split
                and all(value is not None for value in row.measurements)]
    reference = [quantiles(column, n=100, method="inclusive") for column in zip(*training, strict=True)]
    baseline = package_files("cnc_team.agents").joinpath("forecast_model.json")
    with as_file(baseline) as path:
        model, version = _load_model(str(path))
    minutes, active, files = [], [], []
    for path in paths:
        values, snapshots, metadata = _hurco_windows(path)
        minutes.extend(values)
        active.extend(snapshots)
        files.append(metadata)
    if not minutes:
        raise ValueError("Нет полных минут с работающим шпинделем.")

    def compare(hurco_rows):
        comparison = {}
        for name, source, hurco in zip(PHYSICAL, reference, zip(*hurco_rows, strict=True), strict=True):
            low, high = source[0], source[98]
            comparison[name] = {
                "a08_p01": low, "a08_median": source[49], "a08_p99": high,
                "hurco_min": min(hurco), "hurco_median": median(hurco), "hurco_max": max(hurco),
                "hurco_below_a08_p01": sum(value < low for value in hurco),
                "hurco_above_a08_p99": sum(value > high for value in hurco),
            }
        return comparison

    high_load = [row for row in active if reference[0][0] <= row[0] <= reference[0][98]]
    scores = [model.physical_only.score(values) for values in minutes]
    return {"model": version, "a08_training_run_points": len(training), "hurco_files": files,
            "hurco_complete_minutes": len(minutes), "comparison": compare(minutes),
            "hurco_snapshots_within_a08_load_range": len(high_load),
            "comparison_within_a08_load_range": compare(high_load) if high_load else None,
            "diagnostic_scores": {"min": min(scores), "median": median(scores), "max": max(scores),
                                  "threshold": model.threshold, "above_threshold": sum(p >= model.threshold for p in scores)},
            "f1": None, "reason": "Для Hurco нет журнала отказов станка и следующих 24 часов наблюдения."}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--mtc", type=Path, nargs="+", required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    report = json.dumps(experiment(args.data, args.mtc), ensure_ascii=False, indent=2)
    with args.out.open("x", encoding="utf-8") as stream:
        stream.write(report + "\n")
    print(report)


if __name__ == "__main__":
    main()
