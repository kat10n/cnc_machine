"""Synthetic file fixture with the participant package's actual layout. No factory data."""
import unittest
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from cnc_team.intake import COMMON_FORMATS, build_manifest, read_verified


COMMON_DIR = "00_Общие_материалы"


def make_package(root: Path) -> Path:
    team = root / "Команда_4"
    team.mkdir()
    common = root / COMMON_DIR
    common.mkdir()
    for key, suffix in COMMON_FORMATS.items():
        (common / f"!{key}_test{suffix}").write_bytes(key.encode())
    (team / "NP-04.step").write_bytes(b"synthetic STEP fixture")
    (team / "NP-04_Требования.csv").write_text(
        "requirement_id,part_id,element_id\nRQ-25,NP-04,H04\n", encoding="utf-8-sig")
    ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    table = ET.Element(f"{{{ns}}}tbl")
    for key, value in {
        "Деталь": "NP-04 · Учебная деталь", "Материал": "Учебный сплав",
        "Заготовка": "Плита 114 × 74 × 19 мм", "Габариты детали": "110 × 70 × 15 мм",
        "Партия": "24 шт.", "Момент прогноза": "28.11.2026 09:00 мск. Горизонт — 24 часа.",
    }.items():
        row = ET.SubElement(table, f"{{{ns}}}tr")
        for text in (key, value):
            cell = ET.SubElement(row, f"{{{ns}}}tc")
            ET.SubElement(cell, f"{{{ns}}}t").text = text
    with ZipFile(team / "NP-04_Задание.docx", "w") as f:
        f.writestr("word/document.xml", ET.tostring(table))
    return team


class IntakeTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.team = make_package(self.root)

    def test_reproducible_manifest_and_detection_of_changed_file(self):
        first = build_manifest(self.root, part_id="NP-04")
        self.assertEqual(first.job.lot_size, 24)
        self.assertEqual(first.job.stock_mm, (114., 74., 19.))
        self.assertEqual(first.as_of.isoformat(), "2026-11-28T09:00:00+03:00")
        later = build_manifest(self.root, part_id="NP-04", as_of=datetime.now(timezone.utc))
        self.assertEqual(first.dataset_version, later.dataset_version)
        self.assertEqual(read_verified(self.root, later, "A01"), b"synthetic STEP fixture")
        (self.team / "NP-04.step").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "изменился"):
            read_verified(self.root, first, "A01")
        self.assertNotEqual(build_manifest(self.root, part_id="NP-04").dataset_version,
                            first.dataset_version)

    def test_rejects_ambiguous_inputs_wrong_part_and_naive_time(self):
        with self.assertRaisesRegex(ValueError, "часовой пояс"):
            build_manifest(self.root, part_id="NP-04", as_of=datetime(2026, 11, 28))
        with self.assertRaisesRegex(ValueError, "A03 для NP-03"):
            build_manifest(self.root, part_id="NP-03")
        (self.root / "A05_01_other.csv").touch()
        with self.assertRaisesRegex(ValueError, "A05_01.*найдено 2"):
            build_manifest(self.root, part_id="NP-04")

    def test_requirements_really_belong_to_this_part(self):
        path = self.team / "NP-04_Требования.csv"
        path.write_text(path.read_text().replace("NP-04", "NP-01"))
        with self.assertRaisesRegex(ValueError, "A02, строка 2"):
            build_manifest(self.root, part_id="NP-04")

    def test_part_identity_survives_directory_rename_but_duplicate_assignment_is_ambiguous(self):
        self.team.rename(self.root / "Контрольная деталь")
        manifest = build_manifest(self.root, part_id="NP-04")
        self.assertEqual(manifest.files["A01"].path, "Контрольная деталь/NP-04.step")
        self.team.mkdir()
        (self.team / "NP-04_Задание.docx").touch()
        with self.assertRaisesRegex(ValueError, "A03 для NP-04.*найдено 2"):
            build_manifest(self.root, part_id="NP-04")

    def test_selects_inputs_by_filename_across_the_archive(self):
        original = build_manifest(self.root, part_id="NP-04")
        nested = self.root / "Входные данные" / "Справочники"
        nested.parent.mkdir()
        (self.root / COMMON_DIR).rename(nested)
        (self.team / "NP-04.step").rename(nested.parent / "NP-04.STP")
        (self.team / "NP-04_Требования.csv").rename(self.root / "NP-04_Требования.CSV")
        (nested / "!A04_test.docx").rename(self.root / "A04.DOCX")

        renamed = build_manifest(self.root, part_id="NP-04")
        self.assertEqual(original.dataset_version, renamed.dataset_version)
        self.assertEqual(renamed.files["A04"].path, "A04.DOCX")
        self.assertEqual(renamed.files["A01"].path, "Входные данные/NP-04.STP")
        self.assertEqual(renamed.files["A02"].path, "NP-04_Требования.CSV")

        (nested / "!A10_01.CSV").write_bytes(b"observations")
        (self.root / "A10_010.csv").touch()
        with_observations = build_manifest(self.root, part_id="NP-04")
        self.assertEqual(read_verified(self.root, with_observations, "A10_01"), b"observations")

        (self.root / "NP-04_Требования.CSV").unlink()
        with self.assertRaisesRegex(ValueError, "A02 для NP-04.*найдено 0"):
            build_manifest(self.root, part_id="NP-04")
