"""Структурная проверка четырёх командных ZIP одной версией импортёра."""
import argparse
import csv
import io
import json
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from uuid import uuid4
from zipfile import BadZipFile, ZipFile

from .contracts import RunContext
from .intake import PARTS_DIR, build_manifest, read_verified
from .runtime import initial_requests


def check_package(directory: Path, team: int, revision: str):
    part = f"NP-{team:02}"
    matches = sorted(directory.glob(f"*{team:02}_Komanda_{team}.zip"))
    if len(matches) != 1:
        raise ValueError(f"Ожидался один ZIP участника {team}, найдено {len(matches)}.")
    with TemporaryDirectory(prefix=f"cnc-{part}-") as tmp:
        root = Path(tmp)
        with ZipFile(matches[0]) as archive:
            # Читаем только содержимое папки материалов выбранного участника.
            for member in archive.infolist():
                parts = PurePosixPath(member.filename).parts
                if not parts or parts[0] != PARTS_DIR:
                    continue
                if ".." in parts or "\\" in member.filename:
                    raise ValueError("В ZIP встретился путь за пределами папки материалов.")
                archive.extract(member, root)
        manifest = build_manifest(root, part_id=part)
        context = RunContext(run_id=uuid4(), part_id=part, revision=revision,
                             dataset_version=manifest.dataset_version, as_of=manifest.as_of)
        initial_requests(context, manifest)
        with io.TextIOWrapper(io.BytesIO(read_verified(root, manifest, "A02")),
                              encoding="utf-8-sig", newline="") as stream:
            rows = list(csv.DictReader(stream))
        required = {"element_id", "parameter", "unit", "x_mm", "y_mm", "z_mm", "nominal_or_limit"}
        missing = required - rows[0].keys()
        if missing:
            raise ValueError(f"A02: отсутствуют колонки для сравнения: {', '.join(sorted(missing))}.")
        # Сравниваем только состав требований и наличие вариации. Правильные
        # размеры и целевые координаты тестовых деталей в отчёт не передаются.
        structure = tuple(sorted((r["element_id"], r["parameter"], r["unit"]) for r in rows))
        dimensions = tuple(sorted((r["element_id"], r["parameter"], r["x_mm"],
                                   r["y_mm"], r["z_mm"], r["nominal_or_limit"]) for r in rows))
        result = {
            "intake": "passed",
            "files": len(manifest.files),
            "a02_rows": len(rows),
            "a02_element_ids": len({r["element_id"] for r in rows}),
            "dataset_version": manifest.dataset_version,
            "a08_sha256": manifest.files["A08"].sha256,
            "a09_sha256": manifest.files["A09"].sha256,
        }
        return result, structure, dimensions


def evaluate(directory: Path, revision: str) -> dict:
    results = []
    structures, dimensions, histories = set(), set(), set()
    for team in (4, 1, 2, 3):
        row = {"part": f"NP-{team:02}", "role": "development" if team == 4 else "transfer_test"}
        try:
            sample, structure, values = check_package(directory, team, revision)
        except (BadZipFile, OSError, ValueError, KeyError, csv.Error) as exc:
            row.update(intake="failed", reason=str(exc))
        else:
            row.update(sample)
            structures.add(structure)
            dimensions.add(values)
            histories.add((sample["a08_sha256"], sample["a09_sha256"]))
        results.append(row)
    tested = [row for row in results if row["role"] == "transfer_test"]
    return {
        "revision": revision,
        "scope": "Проверены импорт файлов, принадлежность строк A02 детали и построение запросов 1/2/6.",
        "parts": results,
        "transfer_intake_passed": sum(row["intake"] == "passed" for row in tested),
        "transfer_intake_total": len(tested),
        "distinct_a08_a09_pairs_among_passed": len(histories),
        "distinct_a02_requirement_layouts_among_passed": len(structures),
        "distinct_a02_coordinate_size_profiles_among_passed": len(dimensions),
        "geometry_matching": {"status": "not_evaluated", "metric": None},
        "process_route": {"status": "not_evaluated", "metric": None},
        "machine_failure_forecast": {"status": "separate_time_split", "metric": None},
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archives", required=True, type=Path,
                        help="Каталог внутренних ZIP 01_Komanda_1 … 04_Komanda_4")
    parser.add_argument("--revision", required=True, help="Версия испытуемого кода, например SHA коммита")
    args = parser.parse_args()
    report = evaluate(args.archives, args.revision)
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return int(any(row["intake"] != "passed" for row in report["parts"]))


if __name__ == "__main__":
    raise SystemExit(main())
