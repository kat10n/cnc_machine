"""Агент 5. Выпуск технологических документов по согласованному маршруту."""
import csv
from io import StringIO
from pathlib import Path
from zipfile import BadZipFile

from docx.opc.exceptions import PackageNotFoundError

from ..contracts import ExportInput, ExportOutput
from ..pipeline import validate_response
from ..runtime import RunFiles
from ._cards import write_cards
from ._summaries import write_summaries
from ._vibration import write_vibration
from .geometry import finished_size_issue


def _directory_names(files: RunFiles, file_id: str, key: str, name: str) -> dict[str, str]:
    rows = csv.DictReader(StringIO(files.read(file_id).decode("utf-8-sig"), newline=""))
    if not {key, name} <= set(rows.fieldnames or ()):
        raise ValueError(f"{file_id}: для оформления карт нужны колонки {key} и {name}.")
    labels = {}
    for line, row in enumerate(rows, start=2):
        code, label = (row[key] or "").strip(), (row[name] or "").strip()
        if not code or not label or code in labels:
            raise ValueError(f"{file_id}, строка {line}: нужны уникальный код и название.")
        labels[code] = label
    return labels


def run(request: ExportInput, *, files: RunFiles) -> ExportOutput:
    """Записывает в выделенный каталог запуска. CLI публикует комплект атомарно."""
    if issue := finished_size_issue(files, request.geometry.bounds_mm):
        raise ValueError(issue.message)
    if (request.forms_file, request.forecast_form_file) != ("A07_01", "A07_02"):
        raise ValueError("Для карт требуются формы A07_01 и A07_02 выбранного комплекта.")
    forms = files.read(request.forms_file)
    forecast_form = files.read(request.forecast_form_file)
    names = _directory_names(files, "A05_02", "operation_id", "operation_name")
    stations = _directory_names(files, "A05_01", "machine_id", "equipment_type")
    steps = {step.operation_number for step in request.review.transitions}
    checks = {check.operation_number for check in request.review.checks}
    for op in request.route.operations:
        if op.operation_code not in names or op.workstation_id not in stations:
            raise ValueError(f"Операция {op.number}: в A05 отсутствует {op.operation_code} или {op.workstation_id}.")
        if op.workstation_id == "Q01" and op.number not in checks:
            raise ValueError(f"Операция {op.number}: для карты контроля нужны проверяемые требования.")
        if op.workstation_id != "Q01" and op.number not in steps:
            raise ValueError(f"Операция {op.number}: в согласованном JSON отсутствуют переходы.")

    # Переносимые ссылки в карточке детали открывают те же байты, что зарегистрированы при импорте.
    sources = files.output_dir / "sources"
    sources.mkdir()
    source_links = {}
    file_ids = ["A01", "A02"]
    if request.rules.extractor_version:
        rule_files = {rule.source.file_id for rule in request.rules.rules}
        file_ids.extend(key for key in ("A04", "A07_01") if key in rule_files)
    for file_id in file_ids:
        suffix = Path(files.manifest.files[file_id].path).suffix.lower()
        target = sources / f"{file_id}{suffix}"
        target.write_bytes(files.read(file_id))
        source_links[file_id] = target.relative_to(files.output_dir).as_posix()

    sketches, sketch_issues = (), ()
    if files.sketch_operations != ():
        from ._sketches import write_sketches
        sketches, sketch_issues = write_sketches(request, files, names, forms)

    try:
        documents = write_cards(request, forms, files.output_dir,
                                operation_names=names, workstation_names=stations, sketches=sketches)
        documents.extend(write_summaries(request, forecast_form, files.output_dir, source_links=source_links))
    except (BadZipFile, PackageNotFoundError, KeyError) as exc:
        raise ValueError("Не удалось прочитать структуру DOCX в формах A07_01 или A07_02.") from exc
    documents.extend(write_vibration(files))
    package = ExportOutput(context=request.context, documents=(*documents, *sketches), sketch_issues=sketch_issues)
    validate_response(request, package, ExportOutput)
    return package
