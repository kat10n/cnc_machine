"""Точки подключения реализаций. Одна роль — один независимо редактируемый модуль."""
from functools import partial

from ..pipeline import Agents
from ..runtime import RunFiles
from . import export, forecast, geometry, review, route, rules


def bind(files: RunFiles) -> Agents:
    return Agents(rules=partial(rules.run, files=files),
                  geometry=partial(geometry.run, files=files),
                  forecast=partial(forecast.run, files=files),
                  route=partial(route.run, files=files),
                  review=partial(review.run, files=files),
                  export=partial(export.run, files=files))
