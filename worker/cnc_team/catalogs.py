"""Чтение справочников выбранной версии комплекта участника."""
import csv
from io import StringIO

from .runtime import RunFiles


def read_table(files: RunFiles, file_id: str, key: str, columns: str) -> dict[str, dict[str, str]]:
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
