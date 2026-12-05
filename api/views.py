"""Представления утверждённого маршрута для HTTP-клиента."""
from pathlib import Path
from typing import Literal
from uuid import UUID

from pydantic import BaseModel
from cnc_team import contracts as c
from cnc_team.run_store import RunStatus


class OperationView(BaseModel):
    operation: c.Operation
    transitions: list[c.Transition]
    requirements: list[c.Requirement]
    inspections: list[c.Inspection]
    documents: list[c.DocumentRef]


class OperationChange(BaseModel):
    op_uid: str
    kind: Literal["added", "removed", "changed"]
    before: OperationView | None = None
    after: OperationView | None = None
    reason: str


class Comparison(BaseModel):
    before_run_id: UUID
    after_run_id: UUID
    before_status: RunStatus
    after_status: RunStatus
    availability_changes: dict[str, bool]
    changes: list[OperationChange]
    issues: list[c.Issue]


def read_package(folder: Path) -> tuple[c.ExportInput, c.ExportOutput]:
    packet = c.ExportInput.model_validate_json((folder / "trace" / "export-01-in.json").read_bytes())
    index = c.ExportOutput.model_validate_json((folder / "response.json").read_bytes())
    if packet.context != index.context:
        raise ValueError("Опись документов принадлежит другому запуску.")
    return packet, index


def operation_views(packet: c.ExportInput, index: c.ExportOutput) -> list[OperationView]:
    views = []
    features = {req.requirement_id: req.feature_id for req in packet.geometry.requirements}
    for op in packet.route.operations:
        checks = [check for check in packet.review.checks if check.operation_number == op.number
                  or features.get(check.requirement_id) in op.feature_ids]
        requirement_ids = {check.requirement_id for check in checks}
        linked_numbers = {op.number, *(check.operation_number for check in checks)}
        views.append(OperationView(
            operation=op,
            transitions=[step for step in packet.review.transitions if step.operation_number == op.number],
            requirements=[req for req in packet.geometry.requirements if req.requirement_id in requirement_ids],
            inspections=checks,
            documents=[doc for doc in index.documents if linked_numbers.intersection(doc.operation_numbers)
                       and (doc.kind in {"operation_card", "inspection_card"}
                            or (doc.kind == "sketch" and op.number in doc.operation_numbers))],
        ))
    return views


def changes_between(before: list[OperationView], after: list[OperationView]) -> list[OperationChange]:
    previous = {row.operation.op_uid: row for row in before}
    current = {row.operation.op_uid: row for row in after}
    if None in previous or None in current:
        raise ValueError("Один из запусков создан без устойчивого идентификатора операции.")
    changes = []
    for uid in dict.fromkeys((*previous, *current)):
        old, new = previous.get(uid), current.get(uid)
        if old is None:
            changes.append(OperationChange(op_uid=uid, kind="added", after=new,
                                           reason=new.operation.rationale))
        elif new is None:
            changes.append(OperationChange(op_uid=uid, kind="removed", before=old,
                                           reason="Операция отсутствует в новом согласованном маршруте."))
        elif old != new:
            old_station = old.operation.workstation_id
            rejection = next((candidate for candidate in new.operation.candidates
                              if candidate.workstation_id == old_station and candidate.status == "rejected"), None)
            reason = new.operation.rationale
            if old_station != new.operation.workstation_id and rejection:
                reason = f"{old_station}: {rejection.message}. {reason}"
            changes.append(OperationChange(op_uid=uid, kind="changed", before=old, after=new, reason=reason))
    return changes
