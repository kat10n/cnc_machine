"""Агент 2 читает геометрию NP-04 и передаёт требования до настоящей ОК-ТК."""
from contextlib import redirect_stderr, redirect_stdout
import csv
from hashlib import sha256
from importlib.util import find_spec
import json
from io import StringIO
import os
from pathlib import Path
import re
from shutil import copytree
from tempfile import TemporaryDirectory
import unittest
from uuid import uuid4
from zipfile import ZipFile

from docx import Document

from cnc_team import agents
from cnc_team.__main__ import main, read_run
from cnc_team.contracts import ExportOutput, GeometryOutput, RouteInput, RunContext
from cnc_team.intake import DatasetManifest, ManifestFile, ProductionAssignment, build_manifest, dataset_digest
from cnc_team.runtime import RunFiles, initial_requests


EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "np04-route"
HOLE_REQUIREMENTS = {"RQ-25", "RQ-26", "RQ-27", "RQ-28"}


@unittest.skipUnless(os.environ.get("CNC_TEAM_DATA"), "Задайте CNC_TEAM_DATA с комплектом команды 4.")
@unittest.skipUnless(find_spec("OCP"), "Установите cnc-team[geometry] для проверки STEP.")
class GeometryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.context, cls.manifest = read_run(EXAMPLE)
        cls.data = Path(os.environ["CNC_TEAM_DATA"]).expanduser().resolve()
        if cls.data.is_file():
            tmp = TemporaryDirectory()
            cls.addClassCleanup(tmp.cleanup)
            with ZipFile(cls.data) as archive:
                cls.data = Path(tmp.name)
                for entry in cls.manifest.files.values():
                    path = cls.data / entry.path
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(archive.read(entry.path))

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def read_geometry(self, data):
        manifest = build_manifest(data, part_id=self.context.part_id)
        context = self.context.model_copy(update={"run_id": uuid4(), "dataset_version": manifest.dataset_version})
        files = RunFiles(data, manifest, self.root)
        geometry_input = initial_requests(context, manifest)[1]
        return agents.bind(files).geometry(geometry_input)

    def edit_requirements(self, data, edit):
        path = data / self.manifest.files["A02"].path
        with path.open(encoding="utf-8-sig", newline="") as stream:
            rows = list(csv.DictReader(stream))
        edit(rows)
        with path.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=rows[0].keys())
            writer.writeheader()
            writer.writerows(rows)

    def test_raw_step_and_a02_reach_the_four_printed_control_rows(self):
        request = initial_requests(self.context, self.manifest)[1]
        input_file = self.root / "geometry-in.json"
        input_file.write_text(request.model_dump_json(), encoding="utf-8")
        output = self.root / "geometry"
        stderr = StringIO()
        with redirect_stdout(StringIO()), redirect_stderr(stderr):
            code = main(["agent", "geometry", "--run", str(EXAMPLE), "--data", str(self.data),
                         "--request", str(input_file), "--out", str(output)])
        self.assertEqual(0, code or 0, stderr.getvalue())
        geometry = GeometryOutput.model_validate_json((output / "response.json").read_bytes())
        self.assertEqual(self.context, geometry.context)
        for actual, expected in zip(geometry.bounds_mm, (110, 70, 15), strict=True):
            self.assertAlmostEqual(expected, actual, places=5)
        self.assertEqual((), geometry.unmatched_requirement_ids)
        self.assertFalse(geometry.requires_engineering_review)
        self.assertEqual(30, len(geometry.requirements))
        features = {f.feature_id: f for f in geometry.features}
        hole = features["H04"]
        self.assertEqual("A01", hole.source.file_id)
        self.assertRegex(hole.source.locator, r"#(?:1477|683)\b")
        for actual, expected in zip(hole.center_mm, (93, 58, 15), strict=True):
            self.assertAlmostEqual(expected, actual, places=5)
        self.assertAlmostEqual(1, abs(hole.axis[2]), places=6)
        self.assertAlmostEqual(10, hole.diameter_mm)
        self.assertAlmostEqual(15, hole.depth_mm)
        self.assertTrue(hole.through)
        self.assertAlmostEqual(6, features["P01"].depth_mm)
        self.assertAlmostEqual(3, features["S01"].depth_mm)
        rows = {r.requirement_id: r for r in geometry.requirements if r.feature_id == "H04"}
        self.assertEqual(HOLE_REQUIREMENTS, set(rows))
        self.assertTrue(all(r.source.file_id == "A02" and r.requirement_id in r.source.locator
                            for r in rows.values()))
        self.assertEqual(("B",), rows["RQ-26"].datum_ids)
        self.assertEqual(("C",), rows["RQ-27"].datum_ids)
        # Оставляем снимки ролей 1 и 6, удаляем даже образец геометрии из запроса.
        payload = json.loads((EXAMPLE / "03-route-in.json").read_bytes())
        del payload["geometry"]
        plan_input = self.root / "route-without-geometry.json"
        plan_input.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        cards = self.root / "cards"
        stderr = StringIO()
        with redirect_stdout(StringIO()), redirect_stderr(stderr):
            code = main(["route-export", "--read-step", "--run", str(EXAMPLE),
                         "--data", str(self.data), "--request", str(plan_input), "--out", str(cards)])
        self.assertEqual(0, code or 0, stderr.getvalue())
        trace = cards / "trace"
        from_step = GeometryOutput.model_validate_json((trace / "geometry-01-out.json").read_bytes())
        routed = RouteInput.model_validate_json((trace / "route-01-in.json").read_bytes())
        self.assertEqual(geometry, from_step)
        self.assertEqual(from_step, routed.geometry)
        output = ExportOutput.model_validate_json((cards / "response.json").read_bytes())
        card = next(doc for doc in output.documents if doc.kind == "inspection_card")
        expected_rows = {
            "RQ-25": ("10,000–10,015 мм", "INS-04"),
            "RQ-26": ("92,9–93,1 мм", "INS-03"),
            "RQ-27": ("57,9–58,1 мм", "INS-03"),
            "RQ-28": ("≤ 1,6 мкм", "INS-05"),
        }
        observed = {}
        for row in Document(cards / card.artifact_id).tables[0].rows[1:]:
            _, feature, limits, method, conclusion = (cell.text for cell in row.cells)
            if feature.startswith("H04 "):
                rid = re.search(r"\bRQ-\d+\b", feature).group()
                self.assertNotIn(rid, observed)
                self.assertEqual("Подлежит измерению", conclusion)
                observed[rid] = (limits, method.splitlines()[-1])
        self.assertEqual(expected_rows, observed)

    def test_conflicting_finished_size_in_a03_stops_card_export(self):
        data = self.root / "changed-assignment"
        copytree(self.data, data)
        path = data / self.manifest.files["A03"].path
        document = Document(path)
        size_row = next(row for row in document.tables[0].rows
                        if row.cells[0].text.strip() == "Габариты детали")
        size_row.cells[1].text = "108 × 70 × 15 мм"
        document.save(path)

        run_dir = self.root / "run"
        with redirect_stdout(StringIO()):
            main(["init", "--part", "NP-04", "--data", str(data), "--revision", "test",
                  "--out", str(run_dir)])
        context, _ = read_run(run_dir)
        payload = json.loads((EXAMPLE / "03-route-in.json").read_bytes())
        for message in (payload, payload["rules"], payload["geometry"], payload["forecast"]):
            message["context"] = context.model_dump(mode="json")
        request = self.root / "route-in.json"
        request.write_text(json.dumps(payload), encoding="utf-8")
        for mode, options in (("step", ["--read-rules", "--read-step"]), ("saved-geometry", [])):
            with self.subTest(mode=mode):
                dest = self.root / mode
                stderr = StringIO()
                with redirect_stdout(StringIO()), redirect_stderr(stderr):
                    code = main(["route-export", *options, "--run", str(run_dir),
                                 "--data", str(data), "--request", str(request), "--out", str(dest)])
                self.assertEqual(2, code, stderr.getvalue())
                result = json.loads((dest / "result.json").read_bytes())
                self.assertEqual("needs_engineer", result["status"])
                for detail in ("X", "108", "110", "A03"):
                    self.assertIn(detail, result["reason"])
                self.assertRegex(result["reason"], "A01|STEP")
                if mode == "step":
                    geometry = GeometryOutput.model_validate_json((dest / "trace/geometry-01-out.json").read_bytes())
                    self.assertTrue(geometry.requires_engineering_review)
                    self.assertEqual((), geometry.unmatched_requirement_ids)
                    self.assertTrue(any("A03" in question for question in geometry.questions))
                self.assertFalse(list(dest.glob("*.docx")))
                self.assertFalse((dest / "trace/export-01-in.json").exists())

    def test_renumbered_step_and_renamed_element_keep_geometric_match(self):
        data = self.root / "renumbered"
        copytree(self.data, data)
        step = data / self.manifest.files["A01"].path
        raw = step.read_bytes()
        # Меняем порядок одной записи: порядковый номер при импорте не является STEP-ID.
        face = re.search(rb"#1477\s*=\s*ADVANCED_FACE\([^;]*;", raw).group()
        raw = raw.replace(face, b"").replace(b"DATA;", b"DATA;\n" + face, 1)
        step.write_bytes(re.sub(rb"#(\d+)", lambda m: f"#{2000 + int(m[1])}".encode(), raw))

        def rename_and_reorder(rows):
            for row in rows:
                if row["element_id"] == "H04":
                    row["element_id"] = "BORE-X"
            rows.reverse()

        self.edit_requirements(data, rename_and_reorder)
        result = self.read_geometry(data)
        self.assertEqual((), result.unmatched_requirement_ids)
        hole = next(f for f in result.features if f.feature_id == "BORE-X")
        self.assertRegex(hole.source.locator, r"#(?:3477|2683)\b")
        self.assertAlmostEqual(10, hole.diameter_mm)
        self.assertEqual(HOLE_REQUIREMENTS, {r.requirement_id for r in result.requirements
                                              if r.feature_id == hole.feature_id})

    def test_partial_cylinder_at_the_requested_axis_is_not_a_through_bore(self):
        # В точке (36, 42) та же поверхность R5 принадлежит углу кармана.
        # Переносим в A02 все координатные основания, оставляя тело неизменным.
        data = self.root / "corner"
        copytree(self.data, data)

        def move_hole(rows):
            for row in rows:
                if row["element_id"] == "H04":
                    row.update(x_mm="36", y_mm="42")
                    if row["parameter"] == "X_оси":
                        row["nominal_or_limit"] = "36"
                    if row["parameter"] == "Y_оси":
                        row["nominal_or_limit"] = "42"

        self.edit_requirements(data, move_hole)
        result = self.read_geometry(data)
        self.assertEqual(HOLE_REQUIREMENTS, set(result.unmatched_requirement_ids))
        self.assertTrue(result.questions)
        self.assertTrue(result.requires_engineering_review)
        self.assertNotIn("H04", {f.feature_id for f in result.features})
        self.assertEqual(30, len(result.requirements))

    def test_two_identical_bores_without_x_remain_ambiguous(self):
        # H01 и H02 имеют общие Y, диаметр, глубину и сторону входа.
        data = self.root / "ambiguous"
        copytree(self.data, data)

        def remove_x(rows):
            rows[:] = [r for r in rows if r["requirement_id"] not in {"RQ-17", "RQ-20"}]
            for row in rows:
                if row["element_id"] in {"H01", "H02"}:
                    row["x_mm"] = ""

        self.edit_requirements(data, remove_x)
        result = self.read_geometry(data)
        self.assertEqual({"RQ-16", "RQ-18", "RQ-19", "RQ-21"}, set(result.unmatched_requirement_ids))
        self.assertTrue(result.questions)
        self.assertFalse({"H01", "H02"} & {f.feature_id for f in result.features})
        self.assertIn("H04", {f.feature_id for f in result.features})

    def test_broken_step_cannot_be_reconstructed_from_a02(self):
        data = self.root / "bad-step"
        copytree(self.data, data)
        step = data / self.manifest.files["A01"].path
        step.write_bytes(b"ISO-10303-21;\nDATA;\n")
        with self.assertRaisesRegex(ValueError, r"A01|STEP") as error:
            self.read_geometry(data)
        self.assertNotIn("установите", str(error.exception))


@unittest.skipUnless(find_spec("OCP"), "Установите cnc-team[geometry] для проверки STEP.")
class SyntheticGeometryTests(unittest.TestCase):
    def test_blind_bore_through_bore_and_external_boss_of_equal_radius(self):
        # Тело с тремя цилиндрами Ø6 создаётся с нуля; учебный архив не нужен.
        from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
        from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakeWire
        from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder, BRepPrimAPI_MakePrism
        from OCP.GC import GC_MakeArcOfCircle
        from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt, gp_Vec
        from OCP.IFSelect import IFSelect_ReturnStatus
        from OCP.STEPControl import STEPControl_StepModelType, STEPControl_Writer

        def cylinder(x, y, z, height):
            axis = gp_Ax2(gp_Pnt(x, y, z), gp_Dir(0, 0, 1))
            return BRepPrimAPI_MakeCylinder(axis, 3, height).Shape()

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            box = BRepPrimAPI_MakeBox(40, 30, 10).Shape()
            solid = BRepAlgoAPI_Cut(box, cylinder(10, 10, 4, 8)).Shape()
            # Две полуокружности образуют общую стенку отверстия, разбитую швами.
            right, left = gp_Pnt(29, 18, -1), gp_Pnt(23, 18, -1)
            upper = GC_MakeArcOfCircle(right, gp_Pnt(26, 21, -1), left).Value()
            lower = GC_MakeArcOfCircle(left, gp_Pnt(26, 15, -1), right).Value()
            wire = BRepBuilderAPI_MakeWire(BRepBuilderAPI_MakeEdge(upper).Edge(),
                                           BRepBuilderAPI_MakeEdge(lower).Edge()).Wire()
            cap = BRepBuilderAPI_MakeFace(wire).Face()
            cutter = BRepPrimAPI_MakePrism(cap, gp_Vec(0, 0, 12)).Shape()
            solid = BRepAlgoAPI_Cut(solid, cutter).Shape()
            solid = BRepAlgoAPI_Fuse(solid, cylinder(30, 6, 9, 5)).Shape()
            writer = STEPControl_Writer()
            path = root / "solid.step"
            mode = STEPControl_StepModelType.STEPControl_AsIs
            self.assertEqual(IFSelect_ReturnStatus.IFSelect_RetDone, writer.Transfer(solid, mode))
            self.assertEqual(IFSelect_ReturnStatus.IFSelect_RetDone, writer.Write(str(path)))

            csv_path = root / "requirements.csv"
            csv_path.write_text(
                "requirement_id,part_id,element_id,feature_type,locator,x_mm,y_mm,z_mm,parameter,"
                "nominal_or_limit,lower_deviation,upper_deviation,unit,reference_bases,measurement_id\n"
                "B,SYN,blind,Глухое отверстие,Ось параллельна Z,10,10,10,Диаметр,6,-0.1,0.1,mm,,\n"
                "T,SYN,through,Сквозное отверстие,Ось параллельна Z,26,18,10,Диаметр,6,-0.1,0.1,mm,,\n"
                "X,SYN,fake,Глухое отверстие,Ось параллельна Z,30,6,14,Диаметр,6,-0.1,0.1,mm,,\n",
                encoding="utf-8")
            entries = {key: ManifestFile(path=file.name, sha256=sha256(file.read_bytes()).hexdigest())
                       for key, file in (("A01", path), ("A02", csv_path))}
            version = dataset_digest("SYN", entries)
            context = RunContext(purpose="fixture", run_id=uuid4(), part_id="SYN", revision="synthetic-v1",
                                 as_of="2026-12-04T09:00:00+03:00", dataset_version=version)
            job = ProductionAssignment(drawing_name="Проба отверстий", finished_mm=(40, 30, 14),
                                       stock_mm=(42, 32, 16), material="Алюминий", lot_size=1)
            manifest = DatasetManifest(part_id="SYN", as_of=context.as_of, job=job,
                                       dataset_version=version, files=entries)
            request = initial_requests(context, manifest)[1]
            output = agents.bind(RunFiles(root, manifest, root)).geometry(request)

        features = {f.feature_id: f for f in output.features}
        self.assertEqual((40.0, 30.0, 14.0), output.bounds_mm)
        self.assertEqual((False, 6.0), (features["blind"].through, features["blind"].depth_mm))
        self.assertEqual((True, 10.0), (features["through"].through, features["through"].depth_mm))
        self.assertNotIn("fake", features)
        self.assertEqual(("X",), output.unmatched_requirement_ids)
        self.assertTrue(output.questions)
        self.assertTrue(output.requires_engineering_review)
