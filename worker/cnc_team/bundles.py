"""Входной ZIP и выданное изменение доступности оборудования."""
import csv
import io
from pathlib import Path, PurePosixPath
import shutil
import stat
from zipfile import ZipFile

from .intake import COMMON_DIR, PARTS_DIR


MAX_UPLOAD = 96 * 1024 * 1024
MAX_UNPACKED = 128 * 1024 * 1024
MAX_CHANGE = 64 * 1024


def unpack_bundle(archive: Path, destination: Path) -> Path:
    with ZipFile(archive) as bundle:
        entries = bundle.infolist()
        if len(entries) > 1024 or sum(entry.file_size for entry in entries) > MAX_UNPACKED:
            raise ValueError("Размер распакованного комплекта превышает лимит.")
        files = []
        seen = set()
        for entry in entries:
            path = PurePosixPath(entry.filename)
            if (not path.parts or path.is_absolute() or ".." in path.parts
                    or any(char in entry.filename for char in ("\\", ":", "\x00"))
                    or stat.S_ISLNK(entry.external_attr >> 16)):
                raise ValueError("В ZIP найден недопустимый путь.")
            key = path.as_posix().casefold()
            if key in seen:
                raise ValueError("В ZIP найдены повторяющиеся пути.")
            seen.add(key)
            if not entry.is_dir():
                files.append((entry, path))
        for entry, path in files:
            target = destination.joinpath(*path.parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            with bundle.open(entry) as source, target.open("xb") as output:
                shutil.copyfileobj(source, output)
    roots = [common.parent for common in destination.rglob(COMMON_DIR) if common.is_dir()]
    if len(roots) != 1:
        raise ValueError(f"В ZIP ожидается одна папка {COMMON_DIR}.")
    root = roots[0]
    return root.parent if root.name == PARTS_DIR else root


def read_availability(payload: bytes) -> dict[str, bool]:
    reader = csv.DictReader(io.StringIO(payload.decode("utf-8-sig"), newline=""))
    if not reader.fieldnames or not {"machine_id", "available"} <= set(reader.fieldnames):
        raise ValueError("Файл изменения должен содержать machine_id и available.")
    changes = {}
    for row in reader:
        station = (row["machine_id"] or "").strip()
        value = (row["available"] or "").strip().casefold()
        if not station or station in changes or value not in {"yes", "no"} or None in row:
            raise ValueError(f"Некорректное изменение доступности в строке {reader.line_num}.")
        changes[station] = value == "yes"
    if not changes:
        raise ValueError("В файле изменения нет строк.")
    return changes
