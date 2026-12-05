"""Аудит учебного прогноза. Запуск: python3 evaluate_forecast.py --data <папка команды>."""
import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

import forecast


CADENCE = timedelta(hours=3)  # A04, U07


@dataclass(frozen=True)
class Failure:
    event_id: str
    start: datetime
    end: datetime | None


@dataclass(frozen=True)
class Window:
    machine: str
    time: datetime
    state: str
    values: tuple[float, ...]
    targets: tuple[Failure, ...]


def load_windows(folder, as_of):
    """Восстановить точки и event_id по U08/U09, исключая окна, которые пересекают границу."""
    failures = defaultdict(list)
    for event in forecast.read_table(folder, "!A09"):
        start = datetime.fromisoformat(event["started_at"])
        if event["event_type"] == "FAILURE" and start <= as_of:
            end = datetime.fromisoformat(event["ended_at"]) if event["ended_at"] else None
            failures[event["machine_id"]].append(Failure(event["event_id"], start, end))

    train, valid = [], []
    for obs in forecast.read_table(folder, "!A08"):
        t = datetime.fromisoformat(obs["timestamp"])
        end_window = t + forecast.HORIZON
        if end_window > as_of:
            continue
        if end_window < forecast.CUTOFF:
            split = train
        elif t >= forecast.CUTOFF:
            split = valid
        else:
            continue
        machine = obs["machine_id"]
        events = failures[machine]
        if any(e.start <= t and (e.end is None or t < e.end) for e in events):
            continue
        targets = tuple(e for e in events if t < e.start <= end_window)
        values = tuple(float(obs[name]) for name in forecast.FEATURES)
        split.append(Window(machine, t, obs["state"], values, targets))
    valid.sort(key=lambda w: (w.machine, w.time))
    return train, valid


def ratio(n, d):
    return f"{n / d:.4f}" if d else "н/д"


def score(windows, alerts):
    """Серия = соседние тревожные 3-часовые точки одного станка."""
    counts = Counter()
    earliest = {}
    series = []
    for w, alert in zip(windows, alerts, strict=True):
        if w.targets:
            counts["tp" if alert else "fn"] += 1
        else:
            counts["fp" if alert else "tn"] += 1
        if not alert:
            continue
        if not series or series[-1][-1].machine != w.machine or w.time - series[-1][-1].time != CADENCE:
            series.append([])
        series[-1].append(w)
        for event in w.targets:
            earliest.setdefault((w.machine, event), w.time)
    false_series = sum(not any(w.targets for w in episode) for episode in series)
    return counts, earliest, len(series), false_series


def show_period(title, windows):
    if not windows:
        print(f"{title}: 0 точек с полным окном.")
        return
    dates = [w.time for w in windows]
    states = dict(sorted(Counter(w.state for w in windows).items()))
    print(f"{title}: {min(dates).isoformat()} — {max(dates).isoformat()}, "
          f"{len(windows)} точек, {sum(bool(w.targets) for w in windows)} положительных, "
          f"состояния {states}")


def show_metrics(name, windows, result):
    counts, earliest, n_series, false_series = result
    tp, fp, fn, tn = (counts[key] for key in ("tp", "fp", "fn", "tn"))
    events = {(w.machine, event) for w in windows for event in w.targets}
    days = len(windows) * CADENCE / timedelta(days=1)
    print(f"\n{name}: TP={tp}, FP={fp}, FN={fn}, TN={tn}")
    print(f"precision={ratio(tp,tp+fp)}, recall={ratio(tp,tp+fn)}, "
          f"F1={ratio(2*tp,2*tp+fp+fn)}, FPR={ratio(fp,fp+tn)}")
    print(f"Предупреждены {len(earliest)} из {len(events)} отказов с доступным окном. "
          f"Серий тревог {n_series}, полностью ложных {false_series}. "
          f"Ложных серий на машино-сутки {ratio(false_series, days)} (наблюдение {days:g} машино-суток).")
    return events


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", required=True, type=Path, help="Один распакованный комплект участника.")
    parser.add_argument("--at", type=datetime.fromisoformat, default=forecast.AS_OF,
                        help="Момент с часовым поясом, по умолчанию из учебного сценария.")
    args = parser.parse_args()
    workshop = forecast.load_workshop(args.data, args.at)
    train, valid = load_windows(args.data, args.at)
    if (len(train), len(valid)) != (workshop.metrics["train"], workshop.metrics["valid"]):
        raise ValueError("Разбиение аудита разошлось с forecast.py.")
    show_period("Обучение", train)
    show_period("Поздняя проверка", valid)
    result = score(valid, (workshop.model.predict(w.values) >= forecast.ALERT for w in valid))
    if any(result[0][key] != workshop.metrics[key] for key in ("tp", "fp", "fn", "tn")):
        raise ValueError("Матрица ошибок аудита разошлась с forecast.py.")
    if not valid:
        print("Метрики на этом срезе ещё не определены.")
        return

    events = show_metrics(f"Логистическая регрессия, порог {forecast.ALERT}", valid, result)
    print("Первая тревога внутри 24-часового горизонта для каждого отказа:")
    for machine, event in sorted(events, key=lambda item: (item[1].start, item[0])):
        t = result[1].get((machine, event))
        lead = f"{t.isoformat()}, за {(event.start - t) / timedelta(hours=1):g} ч" if t else "пропущен"
        print(f"  {machine} {event.event_id} {event.start.isoformat()}  {lead}")
    warning = forecast.FEATURES.index("warning_count")
    baseline = score(valid, (w.values[warning] >= 1 for w in valid))
    show_metrics("Базовое правило warning_count ≥ 1", valid, baseline)

    # Проверка чувствительности к признаку без изменения разбиения и порога.
    def without_warning(w):
        return w.values[:warning] + w.values[warning+1:]

    reduced = forecast.train([without_warning(w) for w in train], [int(bool(w.targets)) for w in train])
    ablation = score(valid, (reduced.predict(without_warning(w)) >= forecast.ALERT for w in valid))
    show_metrics("Регрессия без warning_count", valid, ablation)


if __name__ == "__main__":
    main()
