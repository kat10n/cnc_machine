"""Агент 3. Маршрут и назначение рабочих мест."""
from ..contracts import RouteInput, RouteOutput
from ..runtime import RunFiles


def run(request: RouteInput, *, files: RunFiles) -> RouteOutput:
    """Сначала проверьте применимость и доступность, затем риск и замечания предыдущей попытки."""
    raise NotImplementedError("Агент 3. Маршрут и назначение рабочих мест ещё не подключён к каркасу.")
