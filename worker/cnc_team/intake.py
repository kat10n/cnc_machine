"""Версионирование комплекта участника A01–A09 и контрольных показаний."""
import csv
import hashlib
import io
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field


from .contracts import Job, SizeMM, SourceRef


class ProductionAssignment(Job):
    """Полный ввод A03. Одновременно подходит для поля job каждой агентной роли."""
    drawing_name: str
    finished_mm: SizeMM
    source: SourceRef = SourceRef(file_id="A03", locator="Производственное задание")


class ManifestFile(BaseModel):
    path: str
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class DatasetManifest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    part_id: str
    dataset_version: str = Field(pattern=r"^[0-9a-f]{64}$")
    as_of: AwareDatetime
    job: ProductionAssignment
    files: dict[str, ManifestFile]


PARTS_DIR = "03_Новые_детали_и_чертежи"
COMMON_DIR = "00_Общие_материалы"
COMMON_FORMATS = {
    "A04": ".docx",
    "A05_01": ".csv",
    "A05_02": ".csv",
    "A05_03": ".csv",
    "A06_01": ".csv",
    "A06_02": ".csv",
    "A07_01": ".docx",
    "A07_02": ".docx",
    "A08": ".csv",
    "A09": ".csv",
}
WORD_NS = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}


def _only(paths, name: str) -> Path:
    paths = list(paths)
    if len(paths) != 1:
        raise ValueError(f"{name}: ожидался один файл или каталог, найдено {len(paths)}.")
    return paths[0]


def _select_files(root: Path, part_id: str) -> dict[str, Path]:
    if not re.fullmatch(r"[\w-]+", part_id):
        raise ValueError("Недопустимое обозначение детали.")
    parts = root / PARTS_DIR if (root / PARTS_DIR).is_dir() else root
    common = parts / COMMON_DIR
    if not common.is_dir():
        raise ValueError("Откройте один распакованный комплект участника с 00_Общие_материалы.")
    assignment = _only((p for p in parts.rglob(f"{part_id}_Задание.docx")
                        if p.is_file() and common not in p.parents), f"A03 для {part_id}")
    part_dir = assignment.parent

    files = {
        "A01": _only((p for p in part_dir.iterdir() if p.is_file() and p.stem == part_id and
                      p.suffix.lower() in {".step", ".stp"}), "A01 STEP"),
        "A02": part_dir / f"{part_id}_Требования.csv",
        "A03": assignment,
    }
    drawing = part_dir / f"{part_id}.pdf"
    if drawing.is_file():
        files["A01_PDF"] = drawing
    candidates = [p for p in common.rglob("*") if p.is_file()]
    for file_id, extension in COMMON_FORMATS.items():
        files[file_id] = _only((p for p in candidates if
                                p.name.removeprefix("!").startswith(file_id + "_")
                                and p.suffix.lower() == extension), file_id)
    observations = [p for p in root.rglob("*.csv")
                    if re.fullmatch(r"!?A10_01(?:_.*)?", p.stem) and p.is_file()]
    if observations:
        files["A10_01"] = _only(observations, "A10_01")
    # Optional captures belong to this part, the common materials, or the
    # vibration directory beside the common materials. Exclude other parts.
    recordings = {p for base in (part_dir, common, parts / "Вибрации")
                  for p in base.rglob("*") if p.is_file() and p.suffix.lower() == ".dat"}
    recordings.update(p for p in parts.iterdir() if p.is_file() and p.suffix.lower() == ".dat")
    for path in sorted(recordings):
        relative = path.relative_to(root).as_posix().encode("utf-8")
        files["DAT_" + hashlib.sha256(relative).hexdigest()] = path
    for file_id, path in files.items():
        if not path.is_file() or not path.resolve().is_relative_to(root):
            raise ValueError(f"{file_id}: исходный файл отсутствует или вне папки комплекта.")
    return files


def _dimensions(raw: str) -> tuple[float, float, float]:
    dim = r"(\d+(?:[.,]\d+)?)"
    match = re.search(rf"{dim}\s*[×xх]\s*{dim}\s*[×xх]\s*{dim}\s*мм\b", raw, re.I)
    if not match:
        raise ValueError(f"A03: ожидаются три размера в миллиметрах, получено {raw!r}.")
    x, y, z = (float(v.replace(",", ".")) for v in match.groups())
    if min(x, y, z) <= 0:
        raise ValueError("A03: размеры должны быть положительными.")
    return x, y, z


def _read_job(data: bytes, part_id: str, as_of: datetime | None) -> tuple[ProductionAssignment, datetime]:
    try:
        with ZipFile(io.BytesIO(data)) as doc:
            document = ElementTree.fromstring(doc.read("word/document.xml"))
    except (BadZipFile, KeyError, ElementTree.ParseError) as exc:
        raise ValueError("A03: повреждён документ производственного задания.") from exc
    fields = {}
    for row in document.findall(".//w:tr", WORD_NS):
        cells = ["".join(t.text or "" for t in cell.findall(".//w:t", WORD_NS)).strip()
                 for cell in row.findall("w:tc", WORD_NS)]
        if len(cells) == 2:
            fields[cells[0]] = cells[1]
    try:
        name = re.split(r"\s*[·|]\s*|\s+", fields["Деталь"], maxsplit=1)
        if name[0] != part_id:
            raise ValueError(f"A03: обозначение {name[0]!r} расходится с {part_id}.")
        lot = re.fullmatch(r"(\d+)\s*(?:шт\.?)?", fields["Партия"])
        if not lot or not fields["Материал"]:
            raise ValueError("A03: нужны положительный размер партии и материал.")
        job = ProductionAssignment(
            drawing_name=name[-1], material=fields["Материал"],
            stock_mm=_dimensions(fields["Заготовка"]),
            finished_mm=_dimensions(fields["Габариты детали"]), lot_size=int(lot[1]),
        )
        if as_of is None:
            stamp = re.search(r"(\d{2}\.\d{2}\.\d{4}\s+\d{2}:\d{2})\s+мск",
                              fields["Момент прогноза"], re.I)
            if not stamp:
                raise ValueError("A03: задайте момент прогноза с явным часовым поясом.")
            as_of = datetime.strptime(stamp[1], "%d.%m.%Y %H:%M").replace(
                tzinfo=timezone(timedelta(hours=3)))
        if as_of.utcoffset() is None:
            raise ValueError("Момент прогноза должен иметь явный часовой пояс.")
    except KeyError as exc:
        raise ValueError(f"A03: отсутствует обязательное поле {exc.args[0]!r}.") from exc
    return job, as_of


def _check_requirements(data: bytes, part_id: str) -> None:
    with io.TextIOWrapper(io.BytesIO(data), encoding="utf-8-sig", newline="") as stream:
        rows = csv.DictReader(stream)
        required = {"requirement_id", "part_id", "element_id"}
        if not required.issubset(rows.fieldnames or ()):
            raise ValueError("A02: отсутствуют заголовки requirement_id, part_id или element_id.")
        seen = set()
        for line, row in enumerate(rows, 2):
            code = row["requirement_id"]
            if not code or code in seen or not row["element_id"] or row["part_id"] != part_id:
                raise ValueError(f"A02, строка {line}: проверьте деталь, элемент и уникальность требования.")
            seen.add(code)
        if not seen:
            raise ValueError("A02: таблица требований пуста.")


def build_manifest(root: Path, *, part_id: str, as_of: datetime | None = None) -> DatasetManifest:
    """Хеш версии зависит от ID и байтов файлов. Перенос папки и время запуска его не меняют."""
    root = Path(root).resolve()
    paths = _select_files(root, part_id)
    checked_bytes = {key: paths[key].read_bytes() for key in ("A02", "A03")}
    _check_requirements(checked_bytes["A02"], part_id)
    job, as_of = _read_job(checked_bytes["A03"], part_id, as_of)
    files = {}
    for file_id, path in paths.items():
        if file_id in checked_bytes:
            digest = hashlib.sha256(checked_bytes[file_id]).hexdigest()
        else:
            hasher = hashlib.sha256()
            with path.open("rb") as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    hasher.update(chunk)
            digest = hasher.hexdigest()
        files[file_id] = ManifestFile(path=path.relative_to(root).as_posix(), sha256=digest)
    return DatasetManifest(part_id=part_id, dataset_version=dataset_digest(part_id, files),
                           as_of=as_of, job=job, files=files)


def dataset_digest(part_id: str, files: dict[str, ManifestFile]) -> str:
    hashes = {key: entry.sha256 for key, entry in files.items()}
    encoded = json.dumps([part_id, hashes], sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def read_verified(root: Path, manifest: DatasetManifest, file_id: str) -> bytes:
    """Прочитать файл по контрактному ID и проверить, что он относится к версии запуска."""
    item = manifest.files[file_id]
    root = Path(root).resolve()
    path = (root / item.path).resolve()
    if Path(item.path).is_absolute() or not path.is_relative_to(root):
        raise ValueError(f"{file_id}: путь должен лежать внутри комплекта.")
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != item.sha256:
        raise ValueError(f"{file_id}: файл изменился после импорта. Зарегистрируйте новую версию.")
    return data
