"""Агент 5. Комплект документов."""
from ..contracts import ExportInput, ExportOutput
from ..runtime import RunFiles


def run(request: ExportInput, *, files: RunFiles) -> ExportOutput:
    """Заполните формы A07 из проверенного маршрута. Запишите карты в files.output_dir."""
    raise NotImplementedError("Агент 5. Комплект документов ещё не подключён к каркасу.")
