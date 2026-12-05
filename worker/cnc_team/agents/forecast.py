"""Агент 6. Применение зафиксированной модели риска отказа."""
from datetime import timedelta
from functools import cache
from hashlib import sha256
from importlib.resources import files as package_files
import os
from pathlib import Path
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, Field, FiniteFloat, NonNegativeInt, PositiveInt, TypeAdapter, model_validator

from ..contracts import ForecastInput, ForecastMetrics, ForecastOutput, MachineRisk, Probability
from ..runtime import RunFiles
from ._forecast_data import CADENCE, MACHINES, PHYSICAL, WARNING, read_failures, read_readings
from ._forecast_survival import HOURS, DiscreteSurvival, TIME_FEATURES, sigmoid, survival_estimates


TreeNode = FiniteFloat | tuple[NonNegativeInt, FiniteFloat, PositiveInt, PositiveInt]


class BoostedTrees(BaseModel):
    feature_count: PositiveInt
    initial_logit: FiniteFloat
    trees: tuple[tuple[TreeNode, ...], ...]

    @model_validator(mode="after")
    def validate_trees(self):
        if not self.trees:
            raise ValueError("В модели нет деревьев.")
        for tree in self.trees:
            if not tree:
                raise ValueError("Пустое дерево в модели.")
            for index, node in enumerate(tree):
                if isinstance(node, tuple):
                    feature, _, left, right = node
                    if feature >= self.feature_count or not (index < left < len(tree) and index < right < len(tree)):
                        raise ValueError("Некорректная ветвь дерева.")
        return self

    def score(self, values: tuple[float, ...]) -> float:
        if len(values) != self.feature_count:
            raise ValueError("Неожиданное число признаков прогноза.")
        z = self.initial_logit
        for tree in self.trees:
            node = tree[0]
            while isinstance(node, tuple):
                feature, threshold, left, right = node
                node = tree[left if values[feature] <= threshold else right]
            z += node
        return sigmoid(z)


class ModelArtifact(BaseModel):
    algorithm: Literal["hist-gradient-boosting"]
    max_depth: PositiveInt
    training_cutoff: AwareDatetime
    evaluated_through: AwareDatetime
    threshold: Probability
    training_sources: dict[str, str]
    depth_selection: dict = Field(default_factory=dict)
    primary: BoostedTrees | None
    physical_only: BoostedTrees
    metrics: ForecastMetrics | None
    physical_metrics: ForecastMetrics | None

    @model_validator(mode="after")
    def validate_dimensions(self):
        for model, columns in [(self.primary, len(PHYSICAL) + 1),
                               (self.physical_only, len(PHYSICAL))]:
            if model is not None and model.feature_count != columns:
                raise ValueError("Число признаков модели не соответствует столбцам телеметрии.")
        return self


class BoostedSurvival(BaseModel):
    hazard: BoostedTrees

    @model_validator(mode="after")
    def validate_dimensions(self):
        if self.feature_count < 1:
            raise ValueError("Модель риска интервала должна получать показания и номер интервала.")
        return self

    @property
    def feature_count(self) -> int:
        return self.hazard.feature_count - 1

    def predict(self, values: tuple[float, ...]) -> tuple[float, float]:
        return survival_estimates(1 - self.hazard.score((*values, hour)) for hour in HOURS)


class CascadeModel(BaseModel):
    survival: BoostedSurvival | DiscreteSurvival
    classifier: BoostedTrees

    @model_validator(mode="after")
    def validate_dimensions(self):
        if self.classifier.feature_count != self.survival.feature_count + len(TIME_FEATURES):
            raise ValueError("Классификатор каскада ожидает два дополнительных признака.")
        return self

    def predict(self, values: tuple[float, ...]) -> tuple[float, float]:
        hours, direct_risk = self.survival.predict(values)
        return self.classifier.score((*values, hours, direct_risk)), hours


class CascadeArtifact(BaseModel):
    algorithm: Literal["survival-cascade"] = "survival-cascade"
    training_cutoff: AwareDatetime
    evaluated_through: AwareDatetime
    threshold: Probability
    training_sources: dict[str, str]
    primary: CascadeModel
    physical_only: CascadeModel
    metrics: ForecastMetrics
    physical_metrics: ForecastMetrics

    @model_validator(mode="after")
    def validate_dimensions(self):
        if (self.primary.survival.feature_count, self.physical_only.survival.feature_count) != (
                len(PHYSICAL) + 1, len(PHYSICAL)):
            raise ValueError("Признаки каскада не соответствуют столбцам A08.")
        return self


artifact_adapter = TypeAdapter(Annotated[ModelArtifact | CascadeArtifact, Field(discriminator="algorithm")])


@cache
def _load_model(artifact_path: str | None = None) -> tuple[ModelArtifact | CascadeArtifact, str]:
    path = Path(artifact_path) if artifact_path else package_files(__package__).joinpath("forecast_cascade_model.json")
    data = path.read_bytes()
    model = artifact_adapter.validate_json(data)
    if isinstance(model, CascadeArtifact):
        name = ("Каскад времени до отказа v2, бустинг на двух этапах"
                if isinstance(model.primary.survival, BoostedSurvival) else "Каскад времени до отказа v1")
    else:
        name = f"Гистограммный бустинг v2, глубина {model.max_depth}"
    return model, f"{name} ({sha256(data).hexdigest()[:12]})"


def run(request: ForecastInput, *, files: RunFiles, artifact_path: str | None = None) -> ForecastOutput:
    model, version = _load_model(artifact_path or os.environ.get("CNC_FORECAST_MODEL"))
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
        if reading.warnings is None or model.primary is None:
            predictor = model.physical_only
            fallback.append(machine)
            reason += " Использована отдельная модель без счётчика предупреждений."
        else:
            predictor = model.primary
            values = (*values, reading.warnings)
            reason += f" Предупреждений {reading.warnings}."
        if isinstance(predictor, CascadeModel):
            probability, hours = predictor.predict(values)
            reason += f" Среднее время до отказа с ограничением 72 ч: {hours:.1f} ч."
        else:
            probability = predictor.score(values)
        risks.append(MachineRisk(machine_id=machine, probability=probability, reason=reason))

    evaluated = as_of >= model.evaluated_through
    if fallback and evaluated and model.physical_metrics is not None:
        notes.append(f"Резервная модель для {', '.join(fallback)}. "
                     f"F1 без счётчика на учебной проверке: {model.physical_metrics.value:.3f}.")
    metrics = model.metrics if model.primary is not None else model.physical_metrics
    features = (*PHYSICAL, WARNING) if model.primary is not None else PHYSICAL
    if isinstance(model, CascadeArtifact):
        features = (*features, *TIME_FEATURES)
    return ForecastOutput(context=request.context, model_version=version, risks=tuple(risks),
                          feature_names=features, alert_threshold=model.threshold,
                          data_notes=tuple(notes), metrics=metrics if evaluated else None)
