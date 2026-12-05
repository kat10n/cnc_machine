"""Агент 6. Применение зафиксированной модели риска отказа."""
from datetime import timedelta
from functools import cache
from hashlib import sha256
from importlib.resources import files as package_files
from math import exp

from pydantic import AwareDatetime, BaseModel, FiniteFloat, PositiveFloat, model_validator

from ..contracts import ForecastInput, ForecastMetrics, ForecastOutput, MachineRisk, Probability
from ..runtime import RunFiles
from ._forecast_data import CADENCE, MACHINES, PHYSICAL, WARNING, read_failures, read_readings


class Logit(BaseModel):
    means: tuple[FiniteFloat, ...]
    scales: tuple[PositiveFloat, ...]
    weights: tuple[FiniteFloat, ...]
    intercept: FiniteFloat

    def score(self, values: tuple[float, ...]) -> float:
        z = self.intercept + sum(w * (value - mean) / scale
                                 for value, mean, scale, w in
                                 zip(values, self.means, self.scales, self.weights, strict=True))
        return 1 / (1 + exp(-z)) if z >= 0 else exp(z) / (1 + exp(z))


class ModelArtifact(BaseModel):
    training_cutoff: AwareDatetime
    evaluated_through: AwareDatetime
    threshold: Probability
    training_sources: dict[str, str]
    primary: Logit
    physical_only: Logit
    metrics: ForecastMetrics
    physical_metrics: ForecastMetrics

    @model_validator(mode="after")
    def validate_dimensions(self):
        for model, columns in [(self.primary, len(PHYSICAL) + 1),
                               (self.physical_only, len(PHYSICAL))]:
            if any(len(values) != columns for values in (model.means, model.scales, model.weights)):
                raise ValueError("Число параметров модели не соответствует столбцам телеметрии.")
        return self


@cache
def _load_model() -> tuple[ModelArtifact, str]:
    data = package_files(__package__).joinpath("forecast_model.json").read_bytes()
    return ModelArtifact.model_validate_json(data), f"L2-регрессия v1 ({sha256(data).hexdigest()[:12]})"


def run(request: ForecastInput, *, files: RunFiles) -> ForecastOutput:
    model, version = _load_model()
    as_of = request.context.as_of
    if as_of < model.training_cutoff:
        raise ValueError("Момент прогноза предшествует границе обучения поставленной версии модели.")
    history = read_readings(files.read(request.history_file), request.history_file, as_of)
    events = read_failures(files.read(request.events_file), request.events_file, as_of)
    observations = request.observations_file
    updates = read_readings(files.read(observations), observations, as_of) if observations else {}
    risks = []
    fallback = []
    notes = ["Индекс от 0 до 1, калибровка на производственной истории не выполнялась. "
             "Для расчёта нужен замер не старше 3 ч."]
    for machine in MACHINES:
        previous = history[machine][-1] if history[machine] else None
        added = updates.get(machine, [])
        reading, source = previous, request.history_file
        if added:
            last = added[-1]
            if previous is not None and last.time == previous.time and last != previous:
                raise ValueError(f"{machine}: несовместимые показания A08 и A10 на {last.time.isoformat()}.")
            if previous is None or last.time >= previous.time:
                reading, source = last, observations
            if previous is not None and added[0].time > previous.time:
                start = added[0]
                gap = start.time - previous.time
                if gap > CADENCE:
                    notes.append(f"{machine}: разрыв между A08 и A10 — {gap / timedelta(hours=1):g} ч.")
                if (start.operating_hours is not None and previous.operating_hours is not None
                        and start.operating_hours < previous.operating_hours):
                    notes.append(f"{machine}: на стыке A08/A10 уменьшилась накопленная наработка.")

        recent = reading is not None and as_of - reading.time <= CADENCE
        active = next((event for event in events[machine] if event.active(as_of)), None)
        if active is not None or (recent and reading.state == "FAILURE"):
            reason = (f"Действующий отказ {active.id} по {request.events_file}."
                      if active is not None else f"Состояние FAILURE в {source} на {reading.time.isoformat()}.")
            risks.append(MachineRisk(machine_id=machine, probability=None, status="active_failure", reason=reason))
            continue
        if not recent:
            reason = ("К моменту прогноза нет показаний."
                      if reading is None else f"Последний замер в {source} на {reading.time.isoformat()} старше 3 ч.")
            risks.append(MachineRisk(machine_id=machine, probability=None, status="insufficient_data", reason=reason))
            continue
        if any(value is None for value in reading.measurements):
            risks.append(MachineRisk(machine_id=machine, probability=None, status="insufficient_data",
                                     reason=f"Нет полного набора физических показаний в {source}."))
            continue

        values = tuple(value for value in reading.measurements if value is not None)
        load, temperature, vibration = values
        reason = (f"{source}, {reading.time.isoformat()}, режим {reading.state}. "
                  f"Нагрузка {load:g} %, температура {temperature:g} °C, вибрация {vibration:g} мм/с.")
        if reading.warnings is None:
            probability = model.physical_only.score(values)
            fallback.append(machine)
            reason += " Использована отдельная модель без счётчика предупреждений."
        else:
            probability = model.primary.score((*values, reading.warnings))
            reason += f" Предупреждений {reading.warnings}."
        risks.append(MachineRisk(machine_id=machine, probability=probability, reason=reason))

    evaluated = as_of >= model.evaluated_through
    if fallback and evaluated:
        notes.append(f"Резервная модель для {', '.join(fallback)}. "
                     f"F1 без счётчика на учебной проверке: {model.physical_metrics.value:.3f}.")
    return ForecastOutput(context=request.context, model_version=version, risks=tuple(risks),
                          feature_names=(*PHYSICAL, WARNING), alert_threshold=model.threshold,
                          data_notes=tuple(notes), metrics=model.metrics if evaluated else None)
