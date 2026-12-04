"""Проверки выпуска комплекта агента 5 через ту же команду, которой пользуется команда."""
from contextlib import redirect_stderr, redirect_stdout
from hashlib import sha256
from io import StringIO
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest
from urllib.parse import unquote
from zipfile import ZipFile

from docx import Document
from docx.oxml.ns import qn

from cnc_team.__main__ import main, read_run
from cnc_team.contracts import ExportInput, ExportOutput


EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "np04"
REQUEST = EXAMPLE / "05-export-in.json"


def export(data, output, request=REQUEST):
    errors = StringIO()
    with redirect_stdout(StringIO()), redirect_stderr(errors):
        status = main(["agent", "export", "--run", str(EXAMPLE), "--data", str(data),
                       "--request", str(request), "--out", str(output)])
    return status or 0, errors.getvalue()


class ExportValidationTests(unittest.TestCase):
    def test_invalid_review_or_limits_cannot_publish_a_package(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for defect in ["blocked", "wrong_limit"]:
                with self.subTest(defect=defect):
                    payload = json.loads(REQUEST.read_bytes())
                    if defect == "blocked":
                        payload["review"].update(status="blocked", issues=[{
                            "code": "NO_TOOL", "message": "Нет инструмента",
                            "source": {"file_id": "A06_01", "locator": "T05"},
                        }])
                    else:
                        check = next(c for c in payload["review"]["checks"]
                                     if c["requirement_id"] == "RQ-25")
                        check["upper"] = 10.15
                    damaged = root / "input.json"
                    damaged.write_text(json.dumps(payload), encoding="utf-8")
                    output = root / "documents"
                    status, error = export(root / "without-source-data", output, damaged)
                    self.assertNotEqual(0, status)
                    self.assertIn("approved route" if defect == "blocked" else "RQ-25", error)
                    self.assertFalse(output.exists())


@unittest.skipUnless(os.environ.get("CNC_TEAM_DATA"),
                     "CNC_TEAM_DATA — распакованная папка или ZIP комплекта команды 4")
class NP04ExportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name)
        cls.context, cls.manifest = read_run(EXAMPLE)
        cls.data = Path(os.environ["CNC_TEAM_DATA"]).expanduser().resolve()
        if cls.data.is_file():
            # Из архива извлекаем только относительные пути известного манифеста.
            with ZipFile(cls.data) as package:
                cls.data = cls.root / "source-data"
                for entry in cls.manifest.files.values():
                    target = cls.data / entry.path
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(package.read(entry.path))
        cls.output = cls.root / "export"
        cls.request = ExportInput.model_validate_json(REQUEST.read_bytes())
        status, error = export(cls.data, cls.output)
        if status:
            raise AssertionError(error)
        cls.response = ExportOutput.model_validate_json((cls.output / "response.json").read_bytes())

    def reference(self, kind, number=None):
        refs = [ref for ref in self.response.documents if ref.kind == kind and
                (number is None or number in ref.operation_numbers)]
        self.assertEqual(1, len(refs))
        return refs[0].artifact_id

    def test_route_links_lead_to_the_matching_operation_cards(self):
        self.assertEqual(self.context, self.response.context)
        self.assertEqual(self.context, self.request.context)
        route = Document(self.output / self.reference("route_card"))
        rows = route.tables[0].rows[1:]
        self.assertEqual(len(self.request.route.operations), len(rows))
        for op, row in zip(self.request.route.operations, rows, strict=True):
            with self.subTest(number=op.number):
                self.assertEqual(op.number, row.cells[0].text)
                self.assertIn(op.operation_code, row.cells[1].text)
                self.assertEqual(op.workstation_id, row.cells[3].text)
                links = row._tr.xpath(".//w:hyperlink")
                if op.workstation_id == "LOG01":
                    continue
                self.assertTrue(links)
                kind = "inspection_card" if op.workstation_id == "Q01" else "operation_card"
                expected = self.reference(kind, op.number)
                targets = {route.part.rels[link.get(qn("r:id"))].target_ref for link in links}
                self.assertIn(expected, targets)
                self.assertTrue((self.output / expected).is_file())
        op = Document(self.output / self.reference("operation_card", "070"))
        values = [c.text for c in op.tables[0].rows[1].cells]
        self.assertIn("P60A", values[0])
        self.assertIn("T05", values[2])
        self.assertIn("RES_REAM", values[3])
        self.assertIn("1200", values[3])

    def test_inspections_keep_all_limits_and_await_measurement(self):
        control = Document(self.output / self.reference("inspection_card", "100"))
        checks = {}
        for row in control.tables[0].rows[1:]:
            cells = [c.text for c in row.cells]
            rid = re.search(r"\bRQ-\d+\b", cells[1]).group()
            self.assertNotIn(rid, checks)
            checks[rid] = cells
            self.assertEqual("Подлежит измерению", cells[-1])
        self.assertEqual({f"RQ-{i:02d}" for i in range(1, 31)}, set(checks))
        self.assertEqual("10,000–10,015 мм", checks["RQ-25"][2])
        self.assertIn("INS-04", checks["RQ-25"][3])
        self.assertEqual("≤ 1,6 мкм", checks["RQ-28"][2])
        self.assertEqual("A", checks["RQ-01"][2])

    def test_template_examples_are_removed_and_sources_are_portable(self):
        for ref in self.response.documents:
            artifact = self.output / ref.artifact_id
            self.assertTrue(artifact.is_file())
            if artifact.suffix == ".docx":
                doc = Document(artifact)
                words = "\n".join(doc.element.body.xpath(".//w:t/text()"))
                self.assertNotIn("DEMO-00", words)
                self.assertNotIn("6,62", words)
            if ref.kind == "input_summary":
                links = re.findall(r"\]\(([^)]+)\)", artifact.read_text(encoding="utf-8"))
                hashes = set()
                for link in links:
                    relative = Path(unquote(link))
                    self.assertFalse(relative.is_absolute())
                    hashes.add(sha256((artifact.parent / relative).read_bytes()).hexdigest())
                for key in ("A01", "A02"):
                    self.assertIn(self.manifest.files[key].sha256, hashes)

    def test_forecast_preserves_unavailable_states_and_threshold_equality(self):
        payload = json.loads(REQUEST.read_bytes())
        forecast = payload["forecast"]
        forecast["risks"] = [
            {"machine_id": "M03", "status": "insufficient_data", "probability": None,
             "reason": "Отсутствует новое наблюдение."},
            {"machine_id": "M01", "status": "estimated", "probability": forecast["alert_threshold"]},
            {"machine_id": "M02", "status": "active_failure", "probability": None,
             "reason": "Отказ открыт в журнале A09."},
        ]
        request = self.root / "risk-input.json"
        request.write_text(json.dumps(payload), encoding="utf-8")
        out = self.root / "risk-output"
        status, error = export(self.data, out, request)
        self.assertEqual(0, status, error)
        forecast = Document(out / self.reference("risk_summary"))
        rows = {row.cells[0].text: [c.text for c in row.cells] for row in forecast.tables[0].rows[1:]}
        self.assertEqual({"M01", "M02", "M03"}, set(rows))
        self.assertTrue(all(r[1] == "24" for r in rows.values()))
        self.assertIn("повышенный", rows["M01"][2].lower())
        self.assertIn("отказ", rows["M02"][2].lower())
        self.assertIn("Отказ открыт", rows["M02"][3])
        self.assertIn("недостаточно", rows["M03"][2].lower())
        self.assertIn("Отсутствует новое", rows["M03"][3])

    def test_changed_input_discards_staging_and_preserves_other_export(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for fid in ("A05_01", "A05_02", "A07_01", "A07_02", "A01", "A02"):
                rel = self.manifest.files[fid].path
                local = root / rel
                local.parent.mkdir(parents=True, exist_ok=True)
                content = (self.data / rel).read_bytes()
                local.write_bytes(content + b"altered" if fid == "A02" else content)
            destination = root / "runs" / "bad"
            status, error = export(root, destination)
            self.assertNotEqual(0, status)
            self.assertIn("A02", error)
            self.assertFalse(destination.exists())
            self.assertFalse(any(destination.parent.iterdir()))

        original = (self.output / "response.json").read_bytes()
        status, error = export(self.data, self.output)
        self.assertNotEqual(0, status)
        self.assertEqual(original, (self.output / "response.json").read_bytes())


if __name__ == "__main__":
    unittest.main()
