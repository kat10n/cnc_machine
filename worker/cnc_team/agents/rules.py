"""Агент 1. Выбор применимых правил."""
from ..contracts import RulesInput, RulesOutput
from ..runtime import RunFiles


def run(request: RulesInput, *, files: RunFiles) -> RulesOutput:
    """GigaChat-20B-A3B-instruct выбирает пункты A04. Сверьте ID и цитату с оригиналом."""
    raise NotImplementedError("Агент 1. Выбор применимых правил ещё не подключён к каркасу.")
