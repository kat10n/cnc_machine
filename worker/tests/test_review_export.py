"""Проверка передачи реального результата агента 4 в формы агента 5."""
from contextlib import redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from docx import Document

from cnc_team.__main__ import main
from cnc_team.contracts import ExportInput, ExportOutput, ReviewOutput


EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "np04-review"


@unittest.skipUnless(os.environ.get("CNC_TEAM_DATA"), "Задайте CNC_TEAM_DATA с комплектом команды 4.")
class ReviewExportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        scratch = TemporaryDirectory()
        cls.addClassCleanup(scratch.cleanup)
        cls.root = Path(scratch.name)
        cls.data = Path(os.environ["CNC_TEAM_DATA"]).resolve()
        if cls.data.is_file():
            with ZipFile(cls.data) as archive:
                cls.data = cls.root / "source"
                manifest = json.loads((EXAMPLE / "manifest.json").read_bytes())
                for entry in manifest["files"].values():
                    target = cls.data / entry["path"]
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(archive.read(entry["path"]))

    def run_pair(self, output, request):
        with redirect_stdout(StringIO()):
            return main(["review-export", "--run", str(EXAMPLE), "--data", str(self.data),
                         "--request", str(request), "--forecast", str(EXAMPLE / "06-forecast-out.json"),
                         "--out", str(output)])

    def test_approved_review_reaches_actual_cards(self):
        output = self.root / "approved"
        self.assertEqual(0, self.run_pair(output, EXAMPLE / "04-review-in.json"))
        review = ReviewOutput.model_validate_json((output / "04-review-out.json").read_bytes())
        handoff = ExportInput.model_validate_json((output / "05-export-in.json").read_bytes())
        answer = ExportOutput.model_validate_json((output / "response.json").read_bytes())
        self.assertEqual(review, handoff.review)
        self.assertEqual(handoff.context, answer.context)
        self.assertEqual(("approved", 13, 30), (review.status, len(review.transitions), len(review.checks)))
        step = next(t for t in review.transitions if t.transition_code == "P60A")
        self.assertEqual(("T05", "AH01", "FX02", 1200, 127.5, None),
                         (step.tool_id, step.holder_id, step.fixture_id, step.spindle_rpm, step.feed_mm_min, step.depth_mm))
        ref = next(doc for doc in answer.documents if doc.kind == "operation_card" and step.operation_number in doc.operation_numbers)
        table = Document(output / ref.artifact_id).tables[0]
        printed = "\n".join(cell.text for cell in table.rows[1].cells)
        for value in ("T05", "AH01", "FX02", "1200 об/мин", "127,5 мм/мин"):
            self.assertIn(value, printed)

    def test_missing_preparation_returns_to_route_before_export(self):
        data = json.loads((EXAMPLE / "04-review-in.json").read_bytes())
        ops = data["route"]["operations"]
        pilot = next(op for op in ops if op["operation_code"] == "OP50")
        reamer = next(op for op in ops if op["operation_code"] == "OP60")
        reamer["depends_on"] = pilot["depends_on"]
        ops.remove(pilot)
        changed = self.root / "missing-pilot.json"
        changed.write_text(json.dumps(data), encoding="utf8")
        output = self.root / "rejected"
        self.assertEqual(2, self.run_pair(output, changed))
        self.assertEqual(["04-review-out.json"], [p.name for p in output.iterdir()])
        review = ReviewOutput.model_validate_json((output / "04-review-out.json").read_bytes())
        self.assertEqual("revise", review.status)
        self.assertIn(("MISSING_PREDRILL", reamer["number"]),
                      {(issue.code, issue.operation_number) for issue in review.issues})
