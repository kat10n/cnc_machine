"""Выпуск дополнительных КЭ по согласованному маршруту."""
from __future__ import annotations

import logging
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING

from ..contracts import DocumentRef, ExportInput, Issue, Operation, SourceRef
from ..runtime import RunFiles
from ._cards import operation_file_prefixes
from ._sketch_plan import SketchPlan, build_plan, select_operations

if TYPE_CHECKING:
    from ._sketch_geometry import SketchGeometry
    from ._sketch_sheet import SheetView


log = logging.getLogger(__name__)


def _views(plan: SketchPlan, model: SketchGeometry) -> tuple[SheetView, ...]:
    from ._sketch_geometry import ViewFrame
    from ._sketch_sheet import SheetView

    bounds = model.bounds
    minimum, maximum = bounds[:3], bounds[3:]
    center = tuple((lo + hi) / 2 for lo, hi in zip(minimum, maximum, strict=True))
    feature_center = next((feature.center_mm for feature in plan.features if feature.center_mm), center)
    cut_y = feature_center[1] if plan.operation.operation_code in {"OP30", "OP40", "OP60", "OP70"} else center[1]
    from_below = plan.operation.operation_code == "OP70"
    plan_frame = ViewFrame((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, -1.0 if from_below else 1.0, 0.0))
    cut_frame = ViewFrame((0.0, cut_y, 0.0), (1.0, 0.0, 0.0), (0.0, 0.0, 1.0))
    locators = tuple(feature.source.locator for feature in plan.features)
    projection = model.projection(plan_frame, locators)
    section = model.section(cut_frame, locators)
    if not projection.paths or not section.paths or not (projection.highlighted or section.highlighted):
        raise ValueError("На эскизе не удалось отобразить обрабатываемые поверхности из A01.")
    cut = (plan_frame.project((minimum[0], cut_y, 0.0)), plan_frame.project((maximum[0], cut_y, 0.0)))
    return (SheetView("Вид снизу" if from_below else "Вид сверху", projection, cut=cut),
            SheetView("Сечение А–А", section))


def write_sketches(request: ExportInput, files: RunFiles,
                   operation_names: dict[str, str], template: bytes) -> tuple[tuple[DocumentRef, ...], tuple[Issue, ...]]:
    documents, issues = [], []
    options = files.sketch_operations

    def warn(code: str, message: str, operation: Operation | None = None) -> None:
        issues.append(Issue(code=code, message=message, source=SourceRef(file_id="A01", locator="Карта эскизов"),
                            operation_number=operation.number if operation else None,
                            op_uid=operation.op_uid if operation else None))

    operations = []
    if options is None:
        operations = select_operations(request)
    else:
        for number in dict.fromkeys(options):
            try:
                operations.extend(select_operations(request, (number,)))
            except ValueError as exc:
                warn("SKETCH_OPERATION_UNAVAILABLE", str(exc))
    if not operations:
        if options is None:
            warn("SKETCH_OPERATION_UNAVAILABLE", "В маршруте нет верхнего кармана или чистового развёртывания.")
        return (), tuple(issues)

    try:
        from ._sketch_geometry import SketchGeometry
        from ._sketch_sheet import read_sheet_form, write_sheet
    except ImportError:
        warn("SKETCH_DEPENDENCIES_MISSING", "Для выпуска КЭ установите зависимости worker[sketch].")
        return (), tuple(issues)
    try:
        form = read_sheet_form(template)
    except ValueError as exc:
        warn("SKETCH_FORM_INVALID", str(exc))
        return (), tuple(issues)
    try:
        model = SketchGeometry(files.read("A01"))
    except Exception as exc:
        log.exception("Не удалось прочитать STEP для выпуска КЭ")
        message = str(exc) if isinstance(exc, (ValueError, OSError)) else "Ошибка геометрического ядра при чтении STEP."
        warn("SKETCH_GEOMETRY_FAILED", message)
        return (), tuple(issues)

    prefixes = operation_file_prefixes(request)
    with TemporaryDirectory(prefix=".sketch-", dir=files.output_dir) as stage:
        for operation in operations:
            prefix = prefixes[operation.number]
            artifact = f"sketch-{prefix.removeprefix('op-')}.pdf"
            temporary = Path(stage) / artifact
            try:
                plan = build_plan(request, operation, operation_names[operation.operation_code])
                write_sheet(temporary, form=form, plan=plan, views=_views(plan, model), operation_card=f"{prefix}.docx",
                            drawing_name=files.manifest.job.drawing_name)
                temporary.replace(files.output_dir / artifact)
            except Exception as exc:
                log.exception("Не удалось оформить КЭ для операции %s", operation.number)
                reason = str(exc) if isinstance(exc, (ValueError, OSError)) else "Ошибка построения или записи эскиза."
                warn("SKETCH_EXPORT_FAILED", f"Операция {operation.number}. {reason}", operation)
                continue
            documents.append(DocumentRef(kind="sketch", artifact_id=artifact, operation_numbers=(operation.number,)))
    return tuple(documents), tuple(issues)
