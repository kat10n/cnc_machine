"""Назначения, которые уже проверил и отклонил агент 4 в этом расчёте."""
from .contracts import RejectedAssignment, RouteInput


STATION_ISSUES = frozenset({
    "MACHINE_UNAVAILABLE", "MACHINE_OPERATION_MISMATCH", "CAPACITY_EXCEEDED", "POSITION_LIMIT",
    "MACHINE_LIMIT", "NO_FIXTURE", "NO_TOOL", "NO_HOLDER", "INCOMPATIBLE_MODE",
    "INSPECTION_ASSIGNMENT",
})


def remember_rejections(request: RouteInput) -> tuple[RejectedAssignment, ...]:
    old = {op.number: op for op in request.previous_operations}
    rejected = list(request.rejected_assignments)
    for issue in request.feedback:
        if issue.code in STATION_ISSUES and issue.operation_number in old:
            op = old[issue.operation_number]
            choice = RejectedAssignment(operation_code=op.operation_code, feature_ids=tuple(sorted(op.feature_ids)),
                                        workstation_id=op.workstation_id)
            if choice not in rejected:
                rejected.append(choice)
    return tuple(rejected)
