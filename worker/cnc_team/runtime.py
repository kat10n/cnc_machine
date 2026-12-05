"""Связь переносимых JSON-сообщений с исходными файлами выбранной версии."""
from dataclasses import dataclass
from pathlib import Path

from . import contracts as c
from .intake import DatasetManifest, read_verified


@dataclass(frozen=True)
class RunFiles:
    root: Path
    manifest: DatasetManifest
    output_dir: Path
    sketch_operations: tuple[str, ...] | None = ()

    def read(self, file_id: str) -> bytes:
        return read_verified(self.root, self.manifest, file_id)


def initial_requests(context: c.RunContext, manifest: DatasetManifest
                     ) -> tuple[c.RulesInput, c.GeometryInput, c.ForecastInput]:
    if (context.part_id, context.dataset_version, context.as_of) != (
            manifest.part_id, manifest.dataset_version, manifest.as_of):
        raise ValueError("Контекст не соответствует детали, времени или версии комплекта.")
    return (
        c.RulesInput(context=context, job=manifest.job, rules_file="A04", forms_file="A07_01"),
        c.GeometryInput(context=context, step_file="A01", requirements_file="A02"),
        c.ForecastInput(context=context, history_file="A08", events_file="A09",
                        observations_file="A10_01" if "A10_01" in manifest.files else None),
    )
