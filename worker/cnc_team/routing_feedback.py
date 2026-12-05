"""Назначения, которые уже проверил и отклонил агент 4 в этом расчёте."""
from .contracts import RejectedAssignment, RouteInput


STATION_ISSUES = frozenset({
    "MACHINE_UNAVAILABLE", "MACHINE_OPERATION_MISMATCH", "CAPACITY_EXCEEDED", "POSITION_LIMIT",
    "MACHINE_LIMIT", "NO_FIXTURE", "NO_TOOL", "NO_HOLDER", "INCOMPATIBLE_MODE",
    "INSPECTION_ASSIGNMENT",
})


def remember_rejections(request: RouteInput) -> tuple[RejectedAssignment, ...]:
    old = {op.number: op for op in request.previous_operations}
    rejected = {(item.operation_code, tuple(sorted(item.feature_ids)), item.workstation_id): item
                for item in request.rejected_assignments}
    for issue in request.feedback:
        if issue.code in STATION_ISSUES and issue.operation_number in old:
            op = old[issue.operation_number]
            features = tuple(sorted(op.feature_ids))
            key = op.operation_code, features, op.workstation_id
            if key not in rejected or rejected[key].reason is None:
                rejected[key] = RejectedAssignment(operation_code=op.operation_code, feature_ids=features,
                                                   workstation_id=op.workstation_id, reason=issue)
    return tuple(rejected.values())
