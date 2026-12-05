"""Автономный запуск планировщика, согласование и выпуск карт по комплекту команды 4."""
from contextlib import redirect_stderr, redirect_stdout
import csv
from datetime import datetime
from io import StringIO
import json
import os
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory
import unittest
from uuid import uuid4
from zipfile import ZipFile

from docx import Document

from cnc_team.__main__ import main, read_run
from cnc_team.agents import bind
from cnc_team.contracts import ExportInput, ExportOutput, ReviewInput, ReviewOutput, RouteInput, RouteOutput
from cnc_team.intake import build_manifest
from cnc_team.runtime import RunFiles


EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "np04-route"


class RouteInputContextTests(unittest.TestCase):
    def test_other_run_rejected_before_creating_output(self):
        with TemporaryDirectory() as temp:
            folder = Path(temp)
            request = json.loads((EXAMPLE / "03-route-in.json").read_bytes())
            other = {**request["context"], "run_id": str(uuid4())}
            for message in (request, request["rules"], request["geometry"], request["forecast"]):
                message["context"] = other
            changed = folder / "other.json"
            changed.write_text(json.dumps(request), encoding="utf-8")
            with redirect_stderr(StringIO()):
                self.assertEqual(1, main(["route-export", "--request", str(changed),
                                          "--data", str(folder), "--out", str(folder / "out"),
                                          "--run", str(EXAMPLE)]))
            self.assertFalse((folder / "out").exists())


@unittest.skipUnless(os.environ.get("CNC_TEAM_DATA"), "Задайте CNC_TEAM_DATA с комплектом команды 4.")
class RouteExportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name)
        cls.data = Path(os.environ["CNC_TEAM_DATA"]).expanduser().resolve()
        if cls.data.is_file():
            _, manifest = read_run(EXAMPLE)
            with ZipFile(cls.data) as archive:
                cls.data = cls.root / "source"
                for file in manifest.files.values():
                    dest = cls.data / file.path
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_bytes(archive.read(file.path))
        cls.original = EXAMPLE / "03-route-in.json"

    def execute(self, dest, *options, request=None, run=EXAMPLE, data=None):
        with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            return main(["route-export", "--run", str(run), "--data", str(data or self.data),
                         "--request", str(request or self.original), "--out", str(dest), *options])

    def test_computed_route_reaches_inspections_and_word_cards(self):
        dest = self.root / "normal"
        self.assertEqual(0, self.execute(dest))
        result = json.loads((dest / "result.json").read_bytes())
        self.assertEqual("completed", result["status"])
        attempt = f"{result['attempts']:02d}"
        trace = dest / "trace"
        before = RouteInput.model_validate_json((trace / "route-01-in.json").read_bytes())
        self.assertFalse(before.previous_operations)
        self.assertEqual(before.forecast.model_dump(mode="json"), json.loads((trace / "forecast-01-out.json").read_bytes()))
        self.assertEqual(read_run(EXAMPLE), read_run(dest))
        route = RouteOutput.model_validate_json((trace / f"route-{attempt}-out.json").read_bytes())
        review = ReviewOutput.model_validate_json((trace / f"review-{attempt}-out.json").read_bytes())
        pack = ExportInput.model_validate_json((trace / "export-01-in.json").read_bytes())
        self.assertEqual((route, review), (pack.route, pack.review))
        self.assertEqual("approved", review.status)
        self.assertEqual(30, len(review.checks))
        machining = [op for op in route.operations if op.workstation_id.startswith("M")]
        self.assertEqual({"M01"}, {op.workstation_id for op in machining})
        codes = [op.operation_code for op in machining]
        self.assertLess(codes.index("OP50"), codes.index("OP60"))
        registry = ExportOutput.model_validate_json((dest / "response.json").read_bytes())
        self.assertTrue(all((dest / d.artifact_id).is_file() for d in registry.documents))
        card = next(d for d in registry.documents if d.kind == "route_card")
        rows = Document(dest / card.artifact_id).tables[0].rows[1:]
        self.assertEqual([op.number for op in route.operations], [r.cells[0].text for r in rows])
        self.assertEqual(1, self.execute(dest))

    def test_maintenance_changes_assignments_and_review_at_interval_boundaries(self):
        original = json.loads(self.original.read_bytes())
        morning = None
        for hour, expected in ((11, "M01"), (12, "M02"), (15, "M01")):
            with self.subTest(hour=hour):
                as_of = datetime.fromisoformat(f"2026-11-28T{hour}:00:00+03:00")
                manifest = build_manifest(self.data, part_id="NP-04", as_of=as_of)
                for message in (original, original["rules"], original["forecast"], original["geometry"]):
                    message["context"]["as_of"] = as_of.isoformat()
                request = RouteInput.model_validate(original)
                agents = bind(RunFiles(self.data, manifest, self.root))
                route = agents.route(request)
                self.assertEqual("proposed", route.status)
                pocket = next(op for op in route.operations if op.operation_code == "OP30")
                self.assertEqual(expected, pocket.workstation_id)
                if hour == 11:
                    morning = route
                if hour == 12:
                    rejected = next(c for c in pocket.candidates if c.workstation_id == "M01")
                    self.assertEqual(("rejected", "A09", "E039"),
                                     (rejected.status, rejected.source.file_id, rejected.source.locator))
                    self.assertNotIn("M01", {op.workstation_id for op in route.operations})
                    blocked = agents.route(request.model_copy(update={"unavailable_machine_ids": ("M02",)}))
                    self.assertEqual("blocked", blocked.status)
                    # Независимая проверка получает старый маршрут с M01 на момент ТО.
                    review = agents.review(ReviewInput(context=request.context, job=request.job,
                        rules=request.rules, geometry=request.geometry,
                        route=morning.model_copy(update={"context": request.context}),
                        equipment_file=request.equipment_file, operations_file=request.operations_file,
                        transitions_file=request.transitions_file, resources_file=request.resources_file,
                        cutting_file="A06_02"))
                    self.assertEqual("revise", review.status)
                    self.assertTrue(any(i.code == "MACHINE_UNAVAILABLE" and i.source == rejected.source
                                        and i.operation_number for i in review.issues))

    def test_change_in_shop_reassigns_milling_to_second_center(self):
        dest = self.root / "without-m01"
        self.assertEqual(0, self.execute(dest, "--unavailable", "M01"))
        result = json.loads((dest / "result.json").read_bytes())
        route = RouteOutput.model_validate_json(
            (dest / "trace" / f"route-{result['attempts']:02d}-out.json").read_bytes())
        self.assertNotIn("M01", [op.workstation_id for op in route.operations])
        pocket = next(op for op in route.operations if op.operation_code == "OP30")
        self.assertEqual("M02", pocket.workstation_id)
        original_context, manifest = read_run(EXAMPLE)
        child, saved = read_run(dest)
        self.assertNotEqual(original_context.run_id, child.run_id)
        self.assertEqual(original_context.run_id, child.parent_run_id)
        self.assertEqual(manifest, saved)
        trace_input = dest / "trace" / "route-01-in.json"
        checked = RouteInput.model_validate_json(trace_input.read_bytes())
        self.assertTrue(all(snap.context == child for snap in (checked, checked.rules, checked.geometry, checked.forecast)))
        self.assertEqual(child, route.context)
        # Тот же набор станков при повторном запуске сохраняет происхождение и назначения.
        replay = self.root / "replayed"
        self.assertEqual(0, self.execute(replay, "--unavailable", "M01", run=dest, request=trace_input))
        self.assertEqual((child, manifest), read_run(replay))
        self.assertEqual((dest / "trace" / "route-01-out.json").read_bytes(),
                         (replay / "trace" / "route-01-out.json").read_bytes())

    def test_exclusions_from_message_and_command_accumulate_and_block_export(self):
        request = json.loads(self.original.read_bytes())
        request["unavailable_machine_ids"] = ["M01"]
        changed = self.root / "excluded.json"
        changed.write_text(json.dumps(request), encoding="utf-8")
        dest = self.root / "blocked"
        self.assertEqual(2, self.execute(dest, "--unavailable", "M02", request=changed))
        checked = RouteInput.model_validate_json((dest / "trace" / "route-01-in.json").read_bytes())
        self.assertEqual({"M01", "M02"}, set(checked.unavailable_machine_ids))
        child, saved_manifest = read_run(dest)
        original_context, original_manifest = read_run(EXAMPLE)
        self.assertEqual((original_context.run_id, original_manifest), (child.parent_run_id, saved_manifest))
        self.assertEqual(child, checked.context)
        result = json.loads((dest / "result.json").read_bytes())
        self.assertEqual("blocked", result["status"])
        self.assertTrue(result["issues"])
        self.assertFalse((dest / "response.json").exists())
        self.assertFalse(list(dest.rglob("*.docx")))
        self.assertFalse(list((dest / "trace").glob("export-*.json")))

    def check_holder_change(self, stations):
        # Справочник режима продолжает разрешать переход, но совместимую оправку
        # агент 4 обнаружит только на перечисленных рабочих местах.
        scratch = self.root / f"holder-{stations}"
        scratch.mkdir()
        input_dir = scratch / "data"
        copytree(self.data, input_dir)
        original_context, original_manifest = read_run(EXAMPLE)
        resources = input_dir / original_manifest.files["A06_01"].path
        with resources.open(encoding="utf-8-sig", newline="") as stream:
            records = list(csv.DictReader(stream))
        holder = next(row for row in records if row["resource_id"] == "AH02")
        holder["machine_ids"] = stations
        with resources.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=records[0].keys())
            writer.writeheader()
            writer.writerows(records)
        manifest = build_manifest(input_dir, part_id=original_context.part_id)
        context = original_context.model_copy(update={"run_id": uuid4(), "parent_run_id": original_context.run_id,
                                                      "dataset_version": manifest.dataset_version})
        request = json.loads(self.original.read_bytes())
        for message in (request, request["rules"], request["geometry"], request["forecast"]):
            message["context"] = context.model_dump(mode="json")
        for stem, model in (("context", context), ("manifest", manifest)):
            (scratch / f"{stem}.json").write_text(model.model_dump_json(), encoding="utf-8")
        path = scratch / "03-route-in.json"
        path.write_text(json.dumps(request, ensure_ascii=False), encoding="utf-8")
        dest = scratch / "out"
        code = self.execute(dest, run=scratch, data=input_dir, request=path)
        return code, dest

    def test_real_holder_rejection_reallocates_one_operation_before_export(self):
        code, dest = self.check_holder_change("M02")
        self.assertEqual(0, code)
        result = json.loads((dest / "result.json").read_bytes())
        self.assertEqual(("completed", 2), (result["status"], result["attempts"]))
        trace = dest / "trace"
        first = ReviewOutput.model_validate_json((trace / "review-01-out.json").read_bytes())
        self.assertEqual("revise", first.status)
        self.assertIn("NO_HOLDER", {issue.code for issue in first.issues})
        original = RouteOutput.model_validate_json((trace / "route-01-out.json").read_bytes())
        revised = RouteInput.model_validate_json((trace / "route-02-in.json").read_bytes())
        self.assertEqual((original.operations, first.issues), (revised.previous_operations, revised.feedback))
        corrected = RouteOutput.model_validate_json((trace / "route-02-out.json").read_bytes())
        unchanged = {op.operation_code: op.number for op in original.operations if op.operation_code != "OP15"}
        self.assertEqual(unchanged, {op.operation_code: op.number for op in corrected.operations if op.operation_code != "OP15"})
        self.assertEqual(["015", "090"], [op.number for op in corrected.operations if op.operation_code == "OP15"])
        approved = ExportInput.model_validate_json((trace / "export-01-in.json").read_bytes())
        self.assertEqual("approved", approved.review.status)
        ops = approved.route.operations
        face = next(op for op in ops if op.operation_code == "OP10")
        prior_face = next(op for op in original.operations if op.operation_code == "OP10")
        self.assertEqual(("M01", "M02"), (prior_face.workstation_id, face.workstation_id))
        self.assertTrue(any(op.workstation_id == "M01" for op in ops))
        station = None
        for op in ops:
            if op.workstation_id == "LOG01":
                station = None
            else:
                self.assertIn(station, (None, op.workstation_id), f"Нет перемещения перед {op.number}")
                station = op.workstation_id

    def test_exhausted_station_choices_do_not_cycle(self):
        code, dest = self.check_holder_change("M03")
        self.assertEqual(2, code)
        result = json.loads((dest / "result.json").read_bytes())
        self.assertEqual(("blocked", 3), (result["status"], result["attempts"]))
        trace = dest / "trace"
        final = RouteInput.model_validate_json((trace / "route-03-in.json").read_bytes())
        self.assertIn("M01", [entry.workstation_id for entry in final.rejected_assignments])
        self.assertIn("NO_HOLDER", [x.code for x in final.feedback])
        final_route = RouteOutput.model_validate_json((trace / "route-03-out.json").read_bytes())
        issue = next(i for i in final_route.issues if "OP10" in i.message)
        self.assertIn("держателя", issue.message)
        self.assertEqual({"M01", "M02"}, {c.workstation_id for c in issue.candidates if c.code == "NO_HOLDER"})
        self.assertFalse((trace / "review-03-in.json").exists())
        self.assertFalse((dest / "response.json").exists())
