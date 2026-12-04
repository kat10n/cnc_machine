"""Integration checks against the published handoff files, not the fixture internals."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock
from hashlib import sha256
from uuid import uuid4

from pydantic import ValidationError

from cnc_team import contracts as c
from cnc_team.example import run_example
from cnc_team.intake import COMMON_FORMATS, DatasetManifest, ManifestFile, ProductionAssignment, dataset_digest
from cnc_team.runtime import RunFiles
from cnc_team.pipeline import Agents, run_pipeline


class ExchangeTests(unittest.TestCase):
    def setUp(self):
        workspace = TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.out = Path(workspace.name) / "messages"
        self.result = run_example(self.out)

    def message(self, name, model):
        return model.model_validate_json((self.out / f"{name}.json").read_bytes())

    def test_every_interface_is_available_as_a_standalone_fixture(self):
        exchanges = [
            ("01-rules", c.RulesInput, c.RulesOutput),
            ("02-geometry", c.GeometryInput, c.GeometryOutput),
            ("06-forecast", c.ForecastInput, c.ForecastOutput),
            ("03-route-attempt-01", c.RouteInput, c.RouteOutput),
            ("04-review-attempt-01", c.ReviewInput, c.ReviewOutput),
            ("03-route-attempt-02", c.RouteInput, c.RouteOutput),
            ("04-review-attempt-02", c.ReviewInput, c.ReviewOutput),
            ("05-export", c.ExportInput, c.ExportOutput),
        ]
        self.assertEqual(len(list(self.out.glob("*.json"))), 2 * len(exchanges))
        for prefix, request, response in exchanges:
            with self.subTest(prefix=prefix):
                for suffix, model in [("in", request), ("out", response)]:
                    self.assertEqual(self.message(f"{prefix}-{suffix}", model).context,
                                     self.result.context)
        self.assertEqual(self.message("05-export-out", c.ExportOutput), self.result)

    def test_unresolved_step_face_blocks_export_but_an_informational_note_does_not(self):
        packet = self.message("05-export-in", c.ExportInput).model_dump()
        packet["geometry"]["questions"] = ["Проверить нетипичную стенку STEP."]
        c.ExportInput.model_validate(packet)
        packet["geometry"]["requires_engineering_review"] = True
        with self.assertRaisesRegex(ValidationError, "нетипичную стенку"):
            c.ExportInput.model_validate(packet)

    def test_revision_propagates_from_review_to_route_and_export(self):
        original = self.message("03-route-attempt-01-out", c.RouteOutput)
        rejection = self.message("04-review-attempt-01-out", c.ReviewOutput)
        revision = self.message("03-route-attempt-02-in", c.RouteInput)
        final = self.message("05-export-in", c.ExportInput)
        self.assertEqual(rejection.status, "revise")
        self.assertEqual(revision.previous_operations, original.operations)
        self.assertEqual(revision.feedback, rejection.issues)
        self.assertEqual(revision.feedback[0].code, "MISSING_PREDRILL")
        self.assertNotIn("OP50", [op.operation_code for op in original.operations])
        self.assertEqual([op.operation_code for op in final.route.operations][:2],
                         ["OP50", "OP60"])
        self.assertEqual(final.review.status, "approved")
        requirement = final.geometry.requirements[0]
        check = final.review.checks[0]
        self.assertEqual((check.lower, check.upper, check.instrument_id),
                         (requirement.lower, requirement.upper, requirement.instrument_id))
        self.assertEqual(check.conclusion, "Подлежит измерению")

    def test_export_rejects_old_unapproved_review(self):
        raw = json.loads((self.out / "05-export-in.json").read_text(encoding="utf-8"))
        raw["review"] = self.message("04-review-attempt-01-out", c.ReviewOutput).model_dump()
        with self.assertRaises(ValidationError):
            c.ExportInput.model_validate(raw)

    def run_with_responses(self, route, review, export):
        """Replace a single role while all other handoffs come from the saved examples."""
        agents = Agents(
            rules=lambda _: self.message("01-rules-out", c.RulesOutput),
            geometry=lambda _: self.message("02-geometry-out", c.GeometryOutput),
            forecast=lambda _: self.message("06-forecast-out", c.ForecastOutput),
            route=route, review=review, export=export,
        )
        return run_pipeline(agents, self.message("01-rules-in", c.RulesInput),
                            self.message("02-geometry-in", c.GeometryInput),
                            self.message("06-forecast-in", c.ForecastInput))

    def test_blocked_operation_never_reaches_export(self):
        route = self.message("03-route-attempt-01-out", c.RouteOutput)
        rejection = self.message("04-review-attempt-01-out", c.ReviewOutput)
        blocked = c.ReviewOutput(context=route.context, status="blocked", issues=rejection.issues)
        export = Mock()
        result = self.run_with_responses(lambda _: route, lambda _: blocked, export)
        self.assertEqual(result.status, "blocked")
        self.assertEqual(result.issues, rejection.issues)
        self.assertIsNone(result.export)
        export.assert_not_called()

    def test_unchanged_rejected_proposal_stops_before_second_review(self):
        first = self.message("03-route-attempt-01-out", c.RouteOutput)
        route = Mock(return_value=first)
        review = Mock(return_value=self.message("04-review-attempt-01-out", c.ReviewOutput))
        export = Mock()
        result = self.run_with_responses(route, review, export)
        self.assertEqual(result.status, "needs_engineer")
        self.assertEqual(result.attempts, 2)
        self.assertEqual(route.call_count, 2)
        review.assert_called_once()
        export.assert_not_called()

    def test_exported_card_cannot_reference_an_unknown_operation(self):
        last = self.message("05-export-in", c.ExportInput)
        docs = list(self.result.documents)
        index = next(i for i, doc in enumerate(docs) if doc.kind == "operation_card")
        docs[index] = docs[index].model_copy(update={"operation_numbers": ("999",)})
        wrong = c.ExportOutput(context=self.result.context, documents=docs)
        with self.assertRaises(ValueError):
            self.run_with_responses(lambda _: last.route, lambda _: last.review, lambda _: wrong)

    def test_existing_files_are_preserved(self):
        original = (self.out / "05-export-out.json").read_bytes()
        with self.assertRaises(FileExistsError):
            run_example(self.out)
        self.assertEqual((self.out / "05-export-out.json").read_bytes(), original)


class LinkedExampleTests(unittest.TestCase):
    def test_linked_fixture_reuses_inputs_but_has_its_own_context(self):
        from datetime import datetime, timezone
        from cnc_team.__main__ import read_run

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            files = {}
            for key in ["A01", "A02", "A03", *COMMON_FORMATS]:
                content = f"test file {key}".encode()
                (root / key).write_bytes(content)
                files[key] = ManifestFile(path=key, sha256=sha256(content).hexdigest())
            job = ProductionAssignment(material="test-material", stock_mm=(100, 90, 12),
                                       finished_mm=(95, 88, 10), lot_size=12, drawing_name="Планка")
            manifest = DatasetManifest(
                part_id="NP-04", dataset_version=dataset_digest("NP-04", files),
                as_of=datetime(2026, 11, 28, 6, tzinfo=timezone.utc), job=job, files=files,
            )
            parent = c.RunContext(run_id=uuid4(), part_id=manifest.part_id, revision="source-1",
                                  as_of=manifest.as_of, dataset_version=manifest.dataset_version)
            out = root / "linked"
            result = run_example(out, manifest=manifest, parent_context=parent)
            context, saved = read_run(out)
            self.assertEqual(saved, manifest)
            self.assertEqual(context, result.context)
            self.assertEqual(context.purpose, "fixture")
            self.assertEqual(context.parent_run_id, parent.run_id)
            self.assertNotEqual(context.run_id, parent.run_id)
            self.assertEqual(context.revision, parent.revision)
            request = c.ReviewInput.model_validate_json((out / "04-review-attempt-01-in.json").read_bytes())
            self.assertEqual((request.job.material, request.job.lot_size), ("test-material", 12))
            self.assertEqual(RunFiles(root, saved, out).read(request.operations_file), b"test file A05_02")
            with self.assertRaises(ValueError):
                run_example(root / "partial", parent_context=parent)
            with self.assertRaises(ValueError):
                run_example(root / "mismatch", manifest=manifest,
                            parent_context=parent.model_copy(update={"part_id": "NP-03"}))
            with self.assertRaises(ValueError):
                run_example(root / "nested", manifest=saved, parent_context=context)


if __name__ == "__main__":
    unittest.main()
