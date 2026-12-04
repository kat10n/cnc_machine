"""Агент 4. Проверка маршрута и разработка переходов по справочникам цеха."""
import csv
from io import StringIO

from ..contracts import Issue, ReviewInput, ReviewOutput, SourceRef
from ..runtime import RunFiles
from . import _inspection, _operation_checks, _tooling


def _read_table(files: RunFiles, file_id: str, key: str, columns: str) -> dict[str, dict[str, str]]:
    if file_id not in files.manifest.files:
        raise ValueError(f"В манифесте запуска отсутствует {file_id}.")
    raw = files.read(file_id).decode("utf-8-sig")
    reader = csv.DictReader(StringIO(raw, newline=""), strict=True)
    header = reader.fieldnames or []
    missing = {key, *columns.split()} - set(header)
    if missing or len(set(header)) != len(header):
        raise ValueError(f"{file_id}: проверьте заголовки. Обязательные поля: {key}, {columns}.")
    result = {}
    try:
        for row in reader:
            if None in row or None in row.values():
                raise ValueError(f"{file_id}, строка {reader.line_num}: число полей отличается от заголовка.")
            record = {k: v.strip() for k, v in row.items()}
            row_id = record[key]
            if not row_id or row_id in result:
                raise ValueError(f"{file_id}, строка {reader.line_num}: пустой или повторный {key}.")
            result[row_id] = record
    except csv.Error as exc:
        raise ValueError(f"{file_id}, строка {reader.line_num}: ошибка разбора CSV.") from exc
    return result


def _with_issues(request: ReviewInput, issues: list[Issue]) -> ReviewOutput:
    engineer_codes = _operation_checks.ENGINEER_CODES | _inspection.ENGINEER_CODES | _tooling.ENGINEER_CODES
    status = "needs_engineer" if any(issue.code in engineer_codes for issue in issues) else "revise"
    return ReviewOutput(context=request.context, status=status, issues=tuple(issues))


def run(request: ReviewInput, *, files: RunFiles) -> ReviewOutput:
    """Возвращает либо согласованные переходы и контроль, либо замечания к маршруту."""
    if request.route.status != "proposed":
        return ReviewOutput(context=request.context, status=request.route.status, issues=request.route.issues)
    machines = _read_table(files, request.equipment_file, "machine_id",
                           "available operation_ids capacity_x_mm capacity_y_mm capacity_z_mm "
                           "max_spindle_rpm max_feed_mm_min positioning_limit_mm")
    operations = _read_table(files, request.operations_file, "operation_id",
                             "operation_name method machine_ids transition_ids measurement_ids note")
    transitions = _read_table(files, request.transitions_file, "transition_id",
                              "operation_id action tool_id fixture_ids cutting_resource_id")
    resources = _read_table(files, request.resources_file, "resource_id",
                            "category description machine_ids diameter_mm work_length_mm note")
    modes = _read_table(files, request.cutting_file, "cutting_resource_id",
                        "material tool_id machine_ids n_min_rpm n_max_rpm feed_min_mm_min "
                        "feed_max_mm_min ap_min_mm ap_max_mm")
    requirements = _read_table(files, "A02", "requirement_id",
                               "part_id element_id parameter nominal_or_limit lower_deviation "
                               "upper_deviation unit reference_bases measurement_id locator feature_type x_mm y_mm z_mm")
    issues = _operation_checks.check_operations(request, machines, operations, transitions)
    if issues:
        return _with_issues(request, issues)

    checks, issues = _inspection.plan_inspections(request, machines, operations, resources, requirements)
    selected = []
    for op in request.route.operations:
        transition_ids = operations[op.operation_code]["transition_ids"].split("|")
        for transition_id in (value.strip() for value in transition_ids if value.strip()):
            row = transitions[transition_id]
            try:
                selected.append(_tooling.select_transition(op, row, machines[op.workstation_id],
                                                           resources, modes, request))
            except _tooling.ToolingIssue as exc:
                issues.append(Issue(operation_number=op.number, code=exc.code, message=exc.message,
                                    source=SourceRef(file_id=exc.file_id, locator=exc.locator)))
    if issues:
        return _with_issues(request, issues)
    return ReviewOutput(context=request.context, status="approved", transitions=tuple(selected), checks=tuple(checks))
