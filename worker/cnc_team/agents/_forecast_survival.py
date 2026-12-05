"""Вероятность отказа и ограниченное среднее время по дискретным интервалам."""
from math import exp

from pydantic import BaseModel, FiniteFloat, model_validator


HOURS = tuple(range(6, 73, 6))
TIME_FEATURES = ("expected_hours_capped_72h", "survival_risk_24h")


def sigmoid(logit):
    return 1 / (1 + exp(-logit)) if logit >= 0 else exp(logit) / (1 + exp(logit))


def survival_estimates(interval_survival) -> tuple[float, float]:
    survival, restricted_mean, risk_24h, previous = 1.0, 0.0, 0.0, 0
    for hour, probability in zip(HOURS, interval_survival, strict=True):
        remaining = survival * probability
        restricted_mean += (hour - previous) * (survival + remaining) / 2
        if hour == 24:
            risk_24h = 1 - remaining
        survival, previous = remaining, hour
    return restricted_mean, risk_24h


class DiscreteSurvival(BaseModel):
    weights: tuple[FiniteFloat, ...]
    interval_logits: tuple[FiniteFloat, ...]

    @model_validator(mode="after")
    def validate_dimensions(self):
        if not self.weights or len(self.interval_logits) != len(HOURS):
            raise ValueError("Размерность модели времени до отказа неверна.")
        return self

    def predict(self, values: tuple[float, ...]) -> tuple[float, float]:
        score = sum(value * weight for value, weight in zip(values, self.weights, strict=True))
        return survival_estimates(sigmoid(-score - intercept) for intercept in self.interval_logits)

    @property
    def feature_count(self) -> int:
        return len(self.weights)
