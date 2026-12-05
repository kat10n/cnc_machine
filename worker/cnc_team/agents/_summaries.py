"""Сопроводительные документы агента 5 по согласованному входному сообщению."""
from collections.abc import Mapping, Sequence
from copy import deepcopy
from datetime import datetime
from decimal import Decimal
from html import escape
from io import BytesIO
from pathlib import Path
from urllib.parse import quote

from docx import Document
from docx.oxml import OxmlElement
from docx.text.paragraph import Paragraph

from ._docx_save import save_docx
from ..contracts import DocumentRef, ExportInput, Feature, MachineRisk, Requirement, SourceRef


def _number(value: float) -> str:
    # Preserve the precision carried by JSON, including small tolerance limits.
    digits = format(Decimal(str(value)), "f")
    if "." in digits:
        digits = digits.rstrip("0").rstrip(".")
    return digits.replace(".", ",")


def _dimensions(values: Sequence[float]) -> str:
    return " × ".join(_number(v) for v in values)


def _time(value: datetime) -> str:
    local = value.replace(tzinfo=None).isoformat(sep=" ")
    offset = value.isoformat(sep=" ")[len(local):]
    return f"{local} UTC{offset}"


def _md(value: object) -> str:
    text = " ".join(str(value).splitlines())
    text = escape(text, quote=False).replace("\\", "\\\\")
    for char in ("|", "*", "_", "`", "[", "]"):
        text = text.replace(char, "\\" + char)
    return text


def _row(*fields: object) -> str:
    return "| " + " | ".join(_md(field) for field in fields) + " |"


def _source(item: SourceRef) -> str:
    return f"{item.file_id} / {item.locator}"


def _feature_dimensions(feature: Feature) -> str:
    values = []
    if feature.center_mm is not None:
        values.append("Центр XYZ, мм (" + ", ".join(_number(v) for v in feature.center_mm) + ")")
    if feature.axis is not None:
        values.append("Вектор оси (" + ", ".join(_number(v) for v in feature.axis) + ")")
    if feature.dimensions_mm is not None:
        values.append(f"Размеры {_dimensions(feature.dimensions_mm)} мм")
    if feature.diameter_mm is not None:
        values.append(f"Ø{_number(feature.diameter_mm)} мм")
    if feature.min_corner_radius_mm is not None:
        values.append(f"Наименьший внутренний радиус {_number(feature.min_corner_radius_mm)} мм")
    if feature.depth_mm is not None:
        values.append(f"Глубина {_number(feature.depth_mm)} мм")
    if feature.through is not None:
        values.append("Сквозной элемент" if feature.through else "Несквозной элемент")
    return ". ".join(values) or "—"


def _limits(requirement: Requirement) -> str:
    low, high = requirement.lower, requirement.upper
    if low is not None and high is not None:
        return f"{_number(low)}…{_number(high)}"
    if low is not None:
        return f"≥ {_number(low)}"
    if high is not None:
        return f"≤ {_number(high)}"
    return "—"


def _metadata(request: ExportInput) -> str:
    context = request.context
    purpose = "Учебный пример. " if context.purpose == "fixture" else ""
    return f"{purpose}Редакция {context.revision}. Запуск {context.run_id}."


def _input_summary(request: ExportInput, source_links: Mapping[str, str]) -> str:
    job, geometry = request.job, request.geometry
    lines = [
        f"# Карточка детали {_md(request.context.part_id)}", "", _md(_metadata(request)), "",
        f"- Материал — {_md(job.material)}.",
        f"- Заготовка — {_dimensions(job.stock_mm)} мм.",
        f"- Габариты готовой детали по XYZ — {_dimensions(geometry.bounds_mm)} мм.",
        f"- Производственная партия — {job.lot_size} шт.",
        f"- Момент прогноза — {_time(request.context.as_of)}.",
        f"- Производственное задание — {_md(_source(job.source))}.",
        "", "## Исходные файлы", "",
    ]
    for file_id, label in (("A01", "Модель STEP"), ("A02", "Требования к детали")):
        title = f"{file_id} — {label}"
        if file_id in source_links:
            lines.append(f"- [{title}]({quote(source_links[file_id], safe='/.-_')})")
        else:
            lines.append(f"- {title} (идентификатор файла в манифесте запуска).")
    lines.extend([
        "", "## Элементы детали", "",
        _row("Элемент", "Вид", "Сторона", "Геометрия", "Источник"),
        "| --- | --- | --- | --- | --- |",
    ])
    for feature in geometry.features:
        lines.append(_row(feature.feature_id, feature.kind, feature.side,
                          _feature_dimensions(feature), _source(feature.source)))
    lines.extend([
        "", "## Требования к элементам", "",
        "Пределы указаны как абсолютные допустимые значения в единицах строки.", "",
        _row("ID", "Элемент", "Параметр", "Номинал", "Пределы", "Ед.", "Базы", "Средство", "Источник"),
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ])
    for item in geometry.requirements:
        nominal = _number(item.nominal) if isinstance(item.nominal, float) else item.nominal
        unit = {"mm": "мм", "um": "мкм", "µm": "мкм", "μm": "мкм"}.get(item.unit, item.unit or "—")
        lines.append(_row(item.requirement_id, item.feature_id, item.parameter,
                          nominal if nominal is not None else "—", _limits(item),
                          unit, ", ".join(item.datum_ids) or "—",
                          item.instrument_id or "—", _source(item.source)))
    lines.extend(["", "## Применимые правила цеха", ""])
    for rule in request.rules.rules:
        source = _md(_source(rule.source))
        target = source_links.get(rule.source.file_id)
        if target:
            source = f"[{source}]({quote(target, safe='/.-_')})"
        lines.extend([
            f"**{_md(rule.rule_id)}** — {_md(rule.applies_to)}.", "",
            f"> {_md(rule.quote)}", "", f"Источник — {source}.", "",
        ])
    if not request.rules.rules:
        lines.append("Список правил на входе пуст. См. перечень вопросов технологу.")
    answer = request.rules.question_answer
    if answer:
        lines.extend(["", "## Вопрос технолога по A04", "", _md(answer.question), "",
                      f"Метод — {_md(answer.model_id)}.", ""])
        for match in answer.matches:
            lines.extend([f"**{_md(_source(match.source))}**", "", f"> {_md(match.quote)}", ""])
        if answer.note:
            lines.append(_md(answer.note))
    return "\n".join(lines).rstrip() + "\n"


def _questions(request: ExportInput) -> str:
    lines = [f"# Вопросы технологу по детали {_md(request.context.part_id)}", "",
             _md(_metadata(request)), ""]
    for heading, items in (("Правила цеха", request.rules.questions),
                           ("Геометрия и требования", request.geometry.questions)):
        if items:
            lines.extend([f"## {heading}", "", *(f"- {_md(q)}" for q in items), ""])
    if not request.rules.questions and not request.geometry.questions:
        lines.append("В согласованном комплекте вопросов к технологу нет.")
    return "\n".join(lines).rstrip() + "\n"


def _set_text(paragraph: Paragraph, value: str) -> None:
    runs = paragraph.runs
    if not runs:
        paragraph.add_run(value)
        return
    runs[0].text = value
    for run in runs[1:]:
        run.text = ""


def _risk_value(risk: MachineRisk, threshold: float | None) -> str:
    if risk.status == "active_failure":
        return "Действующий отказ"
    if risk.status == "insufficient_data":
        return "Недостаточно данных"
    score = risk.probability
    assert score is not None  # MachineRisk validates the estimated state.
    label = _number(float(format(score, ".6g")))
    if threshold is not None:
        label += "\nПовышенный" if score >= threshold else "\nНиже порога"
    return label


def _write_forecast(request: ExportInput, template: bytes, path: Path) -> None:
    doc = Document(BytesIO(template))
    paragraphs = doc.paragraphs
    if len(doc.tables) != 1 or len(paragraphs) != 6:
        raise ValueError("Форма A07_02 должна содержать таблицу прогноза и раздел пояснений.")
    table = doc.tables[0]
    if len(table.rows) < 2 or len(table.columns) != 5 or table.cell(0, 0).text.strip() != "Станок ID":
        raise ValueError("В A07_02 отсутствует пятиграфная таблица с заголовком «Станок ID».")
    forecast = request.forecast
    _set_text(paragraphs[0], f"Сводка прогноза отказов. {request.context.part_id}")
    _set_text(paragraphs[1], _metadata(request))
    _set_text(paragraphs[2], f"Модель «{forecast.model_version}». Момент прогноза {_time(request.context.as_of)}.")
    table.rows[0]._tr.get_or_add_trPr().append(OxmlElement("w:tblHeader"))
    example_row = deepcopy(table.rows[1]._tr)
    for row in table.rows[1:]:
        table._tbl.remove(row._tr)
    for risk in sorted(forecast.risks, key=lambda r: r.machine_id):
        table._tbl.append(deepcopy(example_row))
        assigned = [op.number for op in request.route.operations if op.workstation_id == risk.machine_id]
        choice = "Операции МК " + ", ".join(assigned) if assigned else "В маршруте нет назначений."
        fields = (risk.machine_id, str(forecast.horizon_hours),
                  _risk_value(risk, forecast.alert_threshold),
                  risk.reason or "Индивидуальные признаки не переданы.", choice)
        for cell, field in zip(table.rows[-1].cells, fields, strict=True):
            _set_text(cell.paragraphs[0], field)
    _set_text(paragraphs[3], "Данные и проверка прогноза")
    if forecast.alert_threshold is None:
        threshold = "Граница повышенного риска не задана."
    else:
        threshold = f"Риск считается повышенным при индексе ≥ {_number(forecast.alert_threshold)}."
    _set_text(paragraphs[4], threshold)
    if m := forecast.metrics:
        metrics = (f"{m.metric} = {_number(m.value)}. Число строк для обучения — {m.training_rows}, "
                   f"для проверки — {m.validation_rows}. Период проверки с {_time(m.validation_start)} "
                   f"по {_time(m.validation_end)}.")
    else:
        metrics = "Метрики и период проверки модели на входе отсутствуют."
    _set_text(paragraphs[5], metrics)
    if forecast.feature_names:
        doc.add_paragraph("Признаки модели — " + ", ".join(forecast.feature_names) + ".")
    for note in forecast.data_notes:
        doc.add_paragraph(note)
    # The approved route is the source of the reasons. Risk alone cannot establish
    # whether another machine was applicable or whether a substitution occurred.
    machine_ids = {risk.machine_id for risk in forecast.risks}
    rationales: dict[tuple[str, str], list[str]] = {}
    for op in request.route.operations:
        if op.workstation_id in machine_ids:
            rationales.setdefault((op.workstation_id, op.rationale), []).append(op.number)
    if rationales:
        doc.add_heading("Обоснования выбора из согласованного маршрута", level=1)
        for (machine_id, rationale), numbers in rationales.items():
            label = "операция" if len(numbers) == 1 else "операции"
            doc.add_paragraph(f"{machine_id}, {label} {', '.join(numbers)}. {rationale}")
    doc.core_properties.title = f"Сводка прогноза отказов. {request.context.part_id}"
    save_docx(doc, path)


def write_summaries(request: ExportInput, forecast_template: bytes, output_dir: Path,
                    *, source_links: Mapping[str, str] | None = None) -> list[DocumentRef]:
    """Сохранить сводки и вопросы. Пути к копиям A01/A02 заданы относительно output_dir."""
    (output_dir / "part.md").write_text(_input_summary(request, source_links or {}), encoding="utf-8")
    (output_dir / "questions.md").write_text(_questions(request), encoding="utf-8")
    _write_forecast(request, forecast_template, output_dir / "forecast.docx")
    return [DocumentRef(kind="input_summary", artifact_id="part.md"),
            DocumentRef(kind="risk_summary", artifact_id="forecast.docx"),
            DocumentRef(kind="questions", artifact_id="questions.md")]
