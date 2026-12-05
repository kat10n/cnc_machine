"""Заполнение трёх бланков A07_01. Обозначения и порядок поступают из согласованного ТП."""
from __future__ import annotations

from collections import defaultdict
from copy import deepcopy
from decimal import Decimal
from io import BytesIO
from pathlib import Path
import re

from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.shared import RGBColor
from docx.table import Table, _Row
from docx.text.paragraph import Paragraph

from ._docx_save import save_docx
from ..contracts import DocumentRef, ExportInput, Requirement, Transition


_ROUTE = "Маршрутная карта МК"
_PROCESS = "Операционная карта ОК"
_CONTROL = "Операционная карта технического контроля"


def _number(value: float | str) -> str:
    if isinstance(value, str):
        return value
    return format(Decimal(str(value)).normalize(), "f").replace(".", ",")


def _criterion(req: Requirement) -> str:
    unit = {"mm": "мм", "um": "мкм", "deg": "°"}.get(req.unit, req.unit) or ""
    lo, hi = req.lower, req.upper
    if lo is not None and hi is not None:
        # Equal decimal places make fits such as 10,000–10,015 easier to read.
        digits = max(0, *(-Decimal(str(v)).normalize().as_tuple().exponent for v in (lo, hi)))
        value = f"{lo:.{digits}f}–{hi:.{digits}f}".replace(".", ",")
    elif hi is not None:
        value = f"≤ {_number(hi)}"
    elif lo is not None:
        value = f"≥ {_number(lo)}"
    elif req.nominal is not None:
        value = _number(req.nominal)
    else:
        return "Критерий не указан во входных данных"
    return f"{value} {unit}".strip()


def _resources(step: Transition) -> str:
    return "\n".join(v for v in (step.fixture_id, step.holder_id, step.tool_id) if v) or "—"


def _modes(step: Transition) -> str:
    values = [f"{symbol} = {_number(value)} {unit}" for symbol, value, unit in (
        ("n", step.spindle_rpm, "об/мин"), ("F", step.feed_mm_min, "мм/мин"),
        ("ap", step.depth_mm, "мм"),
    ) if value is not None]
    if step.mode_id:
        values.append(step.mode_id)
    return "\n".join(values) or "—"


def _form(template: bytes, title: str, columns: int):
    """Из общего файла оставляем только заголовок, шапку, таблицу и пояснение формы."""
    doc = Document(BytesIO(template))
    body = doc.element.body
    headings = [p for p in doc.paragraphs if p.text.strip() == title]
    error = f"A07_01: отсутствует или изменилась форма «{title}»."
    if len(headings) != 1:
        raise ValueError(error)
    heading = headings[0]
    metadata = heading._p.getnext()
    if metadata is None or metadata.tag != qn("w:p"):
        raise ValueError(error)
    grid = metadata.getnext()
    if grid is None or grid.tag != qn("w:tbl"):
        raise ValueError(error)
    table = Table(grid, doc._body)
    if len(table.rows) < 2 or any(len(row.cells) != columns for row in table.rows):
        raise ValueError(error)
    keep = {heading._p, metadata, grid, body.sectPr}
    if title in (_ROUTE, _PROCESS):
        note = grid.getnext()
        if note is not None and note.tag == qn("w:p") and Paragraph(note, doc._body).style.name == "Normal":
            keep.add(note)
    for element in list(body):
        if element not in keep:
            body.remove(element)
    heading.paragraph_format.page_break_before = False
    if title == _PROCESS and note in keep:
        # Сохраняем пояснение единиц; инструкция автору бланка в готовой ОК не нужна.
        legend = Paragraph(note, doc._body)
        _set_text(legend, legend.text.partition("Ссылку на КЭ")[0].rstrip())
    doc.core_properties.title = title
    return doc, heading, Paragraph(metadata, doc._body), table


def _set_text(paragraph, text: str) -> None:
    # Бланк хранит форматирование в абзаце и первом, в т.ч. пустом, run.
    runs = paragraph.runs
    if not runs:
        paragraph.add_run(text)
        return
    runs[0].text = text
    for run in runs[1:]:
        run._element.getparent().remove(run._element)


def _fill(table, rows):
    """Клонируем строку бланка со стилями, ширинами и запретом разрыва."""
    prototype = deepcopy(table.rows[1]._tr)
    for row in table.rows[1:]:
        table._tbl.remove(row._tr)
    for values in rows:
        element = deepcopy(prototype)
        table._tbl.append(element)
        cells = _Row(element, table).cells
        for cell, text in zip(cells, values, strict=True):
            _set_text(cell.paragraphs[0], text)


def _link(paragraph, target: str, label: str):
    link = OxmlElement("w:hyperlink")
    link.set(qn("r:id"), paragraph.part.relate_to(target, RT.HYPERLINK, is_external=True))
    run = paragraph.add_run(label)
    run.font.color.rgb = RGBColor.from_string("245584")
    run.underline = True
    link.append(run._r)
    paragraph._p.append(link)


def _header(heading, metadata, req: ExportInput, title: str, fields: list[str]):
    _set_text(heading, title)
    if req.context.purpose == "fixture":
        fields.insert(0, "Учебный пример")
    context = req.context
    version = f"Расчёт {context.run_id}"
    if context.parent_run_id:
        version += f" · пересчёт от {context.parent_run_id}"
    _set_text(metadata, "    ".join([*fields, f"Редакция {context.revision}"]) + "\n" + version)


def _save(doc, output_dir, name, kind, operation_numbers):
    save_docx(doc, output_dir / name)
    return DocumentRef(kind=kind, artifact_id=name, operation_numbers=operation_numbers)


def operation_file_prefixes(request: ExportInput) -> dict[str, str]:
    # Свободный номер МК не попадает в путь: без каталогов и коллизий на Windows.
    return {
        op.number: "op-" + (op.number if re.fullmatch(r"[0-9]{1,12}", op.number) else f"row-{index}")
        for index, op in enumerate(request.route.operations, 1)
    }


def write_cards(request: ExportInput, template: bytes, output_dir: Path, *,
                operation_names: dict[str, str], workstation_names: dict[str, str],
                sketches: tuple[DocumentRef, ...] = ()) -> list[DocumentRef]:
    operations = request.route.operations
    reqs = {r.requirement_id: r for r in request.geometry.requirements}
    steps, checks = defaultdict(list), defaultdict(list)
    for step in request.review.transitions:
        steps[step.operation_number].append(step)
    for check in request.review.checks:
        checks[check.operation_number].append(check)

    by_feature = defaultdict(list)
    for check in request.review.checks:
        by_feature[reqs[check.requirement_id].feature_id].append(check)
    prefixes = operation_file_prefixes(request)
    sketch_by_number = {doc.operation_numbers[0]: doc for doc in sketches}
    refs, targets = [], defaultdict(list)
    for op in operations:
        number = op.number
        file_prefix = prefixes[number]
        label = operation_names[op.operation_code]
        identity = [f"Деталь {request.context.part_id}", f"№ операции {number} ({op.operation_code})",
                    f"Рабочее место {op.workstation_id}"]
        if op.workstation_id not in {"Q01", "LOG01"}:
            doc, heading, meta, table = _form(template, _PROCESS, 5)
            _header(heading, meta, request, f"ОК-{number}   {label}",
                    [*identity, f"Установ и базы — {op.setup}"])
            check_refs = defaultdict(list)
            for feature_id in op.feature_ids:
                for check in by_feature[feature_id]:
                    check_refs[check.operation_number].append(check.requirement_id)
            for check in checks[number]:
                check_refs[number].append(check.requirement_id)
            control = "\n".join(f"ОК-ТК-{n}" for n in check_refs) or "Связь с проверкой не задана"
            content = []
            for i, step in enumerate(steps[number], 1):
                action = step.description
                if step.setup != op.setup:
                    action += "\n" + step.setup
                content.append((f"{i:02d}\n{step.transition_code}",
                                action, _resources(step),
                                _modes(step), control))
            _fill(table, content)
            if not content:
                doc.add_paragraph("Переходы обработки для этой операции во входных данных отсутствуют.")
            for n, ids in check_refs.items():
                p = doc.add_paragraph()
                _link(p, f"{prefixes[n]}-qc.docx", f"ОК-ТК-{n}")
                p.add_run(" — контроль элементов операции по " + ", ".join(dict.fromkeys(ids)) + ".")
            if sketch := sketch_by_number.get(number):
                p = doc.add_paragraph()
                _link(p, sketch.artifact_id, f"КЭ-{number} (PDF)")
                p.add_run(" — эскиз операции.")
            ref = _save(doc, output_dir, f"{file_prefix}.docx", "operation_card", [number])
            refs.append(ref)
            targets[number].append((ref.artifact_id, f"ОК-{number}"))
        if checks[number] or op.workstation_id == "Q01":
            doc, heading, meta, table = _form(template, _CONTROL, 5)
            _header(heading, meta, request, f"ОК-ТК-{number}   Технический контроль",
                    [*identity, f"Установ и базы — {op.setup}"])
            rows = []
            for i, check in enumerate(checks[number], 1):
                req = reqs[check.requirement_id]
                parameter = req.parameter.replace("_", " ")
                element = f"{req.feature_id} · {parameter}\n{req.requirement_id}"
                if req.datum_ids:
                    element += "\nБазы " + ", ".join(req.datum_ids)
                rows.append((f"{i:02d}", element, _criterion(req),
                             f"{check.method}\n{check.instrument_id}", check.conclusion))
            _fill(table, rows)
            if not rows:
                doc.add_paragraph("Параметры контроля для этой операции во входных данных отсутствуют.")
            if op.workstation_id == "Q01":
                for step in steps[number]:
                    details = [step.transition_code, step.description, step.setup]
                    details.extend(s for s in (_resources(step), _modes(step)) if s != "—")
                    doc.add_paragraph(" — ".join(details))
            ref = _save(doc, output_dir, f"{file_prefix}-qc.docx", "inspection_card", [number])
            refs.append(ref)
            targets[number].append((ref.artifact_id, f"ОК-ТК-{number}"))

    doc, heading, meta, table = _form(template, _ROUTE, 7)
    job = request.job
    stock = " × ".join(_number(v) for v in job.stock_mm)
    _header(heading, meta, request, _ROUTE, [f"Деталь {request.context.part_id}",
            f"Материал {job.material}", f"Заготовка {stock} мм", f"Партия {job.lot_size} шт."])
    route_rows = []
    for op in operations:
        name = f"{operation_names[op.operation_code]}\n{op.operation_code}"
        route_rows.append((op.number, name, workstation_names[op.workstation_id], op.workstation_id,
                           _number(op.setup_min_per_batch) if op.setup_min_per_batch is not None else "—",
                           _number(op.piece_min) if op.piece_min is not None else "—",
                           "" if targets[op.number] else "МК"))
    _fill(table, route_rows)
    for row, op in zip(table.rows[1:], operations, strict=True):
        paragraph = row.cells[-1].paragraphs[0]
        for j, (target, label) in enumerate(targets[op.number]):
            if j:
                paragraph.add_run().add_break()
            _link(paragraph, target, label)
    for op in operations:
        if op.workstation_id == "LOG01":
            for step in steps[op.number]:
                details = [f"Перемещение {op.number} ({step.transition_code})",
                           step.description, step.setup]
                details.extend(s for s in (_resources(step), _modes(step)) if s != "—")
                doc.add_paragraph(" — ".join(details))
    if any(op.piece_min is None or op.setup_min_per_batch is None for op in operations):
        doc.add_paragraph("Прочерк в графе времени означает, что норма отсутствует во входных данных.")
    ref = _save(doc, output_dir, "route.docx", "route_card", [op.number for op in operations])
    return [ref, *refs]
