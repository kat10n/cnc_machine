"""Агент 4. Проверка маршрута и разработка переходов по справочникам цеха."""
from ..catalogs import read_table

from ..contracts import Issue, ReviewInput, ReviewOutput, SourceRef
from ..runtime import RunFiles
from . import _inspection, _operation_checks, _tooling
from ._stations import active_machine_stops
from .geometry import finished_size_issue


def _with_issues(request: ReviewInput, issues: list[Issue]) -> ReviewOutput:
    engineer_codes = _operation_checks.ENGINEER_CODES | _inspection.ENGINEER_CODES | _tooling.ENGINEER_CODES
    status = "needs_engineer" if any(issue.code in engineer_codes for issue in issues) else "revise"
    return ReviewOutput(context=request.context, status=status, issues=tuple(dict.fromkeys(issues)))


def run(request: ReviewInput, *, files: RunFiles) -> ReviewOutput:
    """Возвращает либо согласованные переходы и контроль, либо замечания к маршруту."""
    if issue := finished_size_issue(files, request.geometry.bounds_mm):
        return ReviewOutput(context=request.context, status="needs_engineer", issues=(issue,))
    if request.rules.requires_engineering_review:
        return ReviewOutput(context=request.context, status="needs_engineer", issues=request.rules.issues)
    if request.route.status != "proposed":
        return ReviewOutput(context=request.context, status=request.route.status, issues=request.route.issues)
    if request.geometry.requires_engineering_review:
        issue = Issue(code="GEOMETRY_CONFLICT", message=" ".join(request.geometry.questions),
                      source=SourceRef(file_id="A01", locator="Сверка STEP с A02"))
        return ReviewOutput(context=request.context, status="needs_engineer", issues=(issue,))
    machines = read_table(files, request.equipment_file, "machine_id",
                           "available operation_ids capacity_x_mm capacity_y_mm capacity_z_mm "
                           "max_spindle_rpm max_feed_mm_min positioning_limit_mm")
    operations = read_table(files, request.operations_file, "operation_id",
                             "operation_name method machine_ids transition_ids measurement_ids note")
    transitions = read_table(files, request.transitions_file, "transition_id",
                              "operation_id action tool_id fixture_ids cutting_resource_id")
    resources = read_table(files, request.resources_file, "resource_id",
                            "category description machine_ids diameter_mm work_length_mm note")
    modes = read_table(files, request.cutting_file, "cutting_resource_id",
                        "material tool_id machine_ids n_min_rpm n_max_rpm feed_min_mm_min "
                        "feed_max_mm_min ap_min_mm ap_max_mm")
    requirements = read_table(files, "A02", "requirement_id",
                               "part_id element_id parameter nominal_or_limit lower_deviation "
                               "upper_deviation unit reference_bases measurement_id locator feature_type x_mm y_mm z_mm")
    issues = _operation_checks.check_operations(request, machines, operations, transitions)
    active_stops = active_machine_stops(files, request.context.as_of)
    for op in request.route.operations:
        if stop := active_stops.get(op.workstation_id):
            issues.append(Issue(code=stop.code, message=f"{op.workstation_id}: {stop.message}.",
                                source=stop.source, operation_number=op.number, op_uid=op.op_uid))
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
