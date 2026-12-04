"""Агент 2. Чтение STEP и требований."""
from ..contracts import GeometryInput, GeometryOutput
from ..runtime import RunFiles


def run(request: GeometryInput, *, files: RunFiles) -> GeometryOutput:
    """Прочитайте A01 через Open CASCADE и свяжите грани с A02 по геометрии и координатам."""
    raise NotImplementedError("Агент 2. Чтение STEP и требований ещё не подключён к каркасу.")
