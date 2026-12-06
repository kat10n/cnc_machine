"""Агент 2 читает геометрию NP-04 и передаёт требования до настоящей ОК-ТК."""
from contextlib import redirect_stderr, redirect_stdout
import csv
from dataclasses import replace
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
from cnc_team.contracts import ExportInput, ExportOutput, GeometryOutput, RouteInput, RunContext
from cnc_team.intake import DatasetManifest, ManifestFile, ProductionAssignment, build_manifest, dataset_digest
from cnc_team.pipeline import run_pipeline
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

    @unittest.skipUnless(find_spec("reportlab"), "Нужны зависимости для выпуска КЭ.")
    def test_operation_view_before_and_after_hole_drilling(self):
        from cnc_team.agents._sketch_geometry import SketchGeometry
        from cnc_team.agents._sketch_plan import build_plan, select_operations
        from cnc_team.agents._sketches import _views

        request = ExportInput.model_validate_json((EXAMPLE.parent / "np04/05-export-in.json").read_bytes())
        request = request.model_copy(update={"geometry": self.read_geometry(self.data)})
        model = SketchGeometry((self.data / self.manifest.files["A01"].path).read_bytes())
        for op in select_operations(request):
            with self.subTest(operation=op.number):
                plan = build_plan(request, op, op.operation_code)
                top, section = _views(plan, model)
                closed_curves = [line for line in top.geometry.paths if len(line) > 10
                                 and all(abs(a-b) < .01 for a, b in zip(line[0], line[-1]))]
                self.assertEqual(len(closed_curves), 0 if op.operation_code == "OP30" else 4)
                self.assertTrue(top.geometry.highlighted)
                self.assertTrue(section.geometry.material)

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

    def test_center_distance_is_checked_against_the_named_step_axis(self):
        data = self.root / "offset"
        copytree(self.data, data)
        def add_offset(rows):
            row = next(r for r in rows if r["element_id"] == "H01" and r["parameter"] == "Диаметр")
            rows.append(dict(row, requirement_id="OFFSET", feature_type="Расположение",
                             parameter="Смещение_центров_относительно_H02_макс", nominal_or_limit="200",
                             lower_deviation="", upper_deviation=""))
        self.edit_requirements(data, add_offset)
        self.assertFalse(self.read_geometry(data).requires_engineering_review)
        for reference, limit in (("H02", "0.01"), ("UNKNOWN", "200"), ("H01", "200")):
            with self.subTest(reference=reference):
                self.edit_requirements(data, lambda rows: rows[-1].update(
                    parameter=f"Смещение_центров_относительно_{reference}_макс", nominal_or_limit=limit))
                result = self.read_geometry(data)
                self.assertTrue(result.requires_engineering_review)
                self.assertIn("OFFSET", result.unmatched_requirement_ids)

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

    def test_side_bores_use_their_own_axis_setup_and_tool_reach(self):
        from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
        from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
        from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
        from OCP.STEPControl import STEPControl_Reader, STEPControl_StepModelType, STEPControl_Writer

        cases = [
            ("Xmax", (-1, 4, 6), (1, 0, 0), (110, 4, 6), 110),
            ("Ymin", (7, -1, 6), (0, 1, 0), (7, 0, 6), 70),
        ]
        snapshot = RouteInput.model_validate_json((EXAMPLE / "03-route-in.json").read_bytes()).forecast
        for face, start, direction, entry, depth in cases:
            with self.subTest(face=face):
                data = self.root / face
                copytree(self.data, data)
                path = data / self.manifest.files["A01"].path
                reader = STEPControl_Reader()
                reader.ReadFile(str(path))
                reader.TransferRoots()
                axis = gp_Ax2(gp_Pnt(*start), gp_Dir(*direction))
                cutter = BRepPrimAPI_MakeCylinder(axis, 3.3, depth + 2).Shape()
                writer = STEPControl_Writer()
                writer.Transfer(BRepAlgoAPI_Cut(reader.OneShape(), cutter).Shape(),
                                STEPControl_StepModelType.STEPControl_AsIs)
                writer.Write(str(path))

                def add_hole(rows):
                    sample = next(r for r in rows if r["requirement_id"] == "RQ-16")
                    rows.append(dict(sample, requirement_id="RQ-31", element_id="H05",
                                     x_mm=str(entry[0]), y_mm=str(entry[1]), z_mm=str(entry[2]),
                                     locator=f"Ось параллельна {face[0]}. Вход со стороны {face}."))

                self.edit_requirements(data, add_hole)
                for long_tool in (False, True):
                    if long_tool:
                        tool_path = data / self.manifest.files["A06_01"].path
                        with tool_path.open(encoding="utf-8-sig", newline="") as stream:
                            tools = list(csv.DictReader(stream))
                        next(row for row in tools if row["resource_id"] == "T03")["work_length_mm"] = str(depth + 10)
                        with tool_path.open("w", encoding="utf-8-sig", newline="") as stream:
                            out = csv.DictWriter(stream, fieldnames=tools[0].keys())
                            out.writeheader()
                            out.writerows(tools)
                    manifest = build_manifest(data, part_id=self.context.part_id)
                    context = self.context.model_copy(update={"dataset_version": manifest.dataset_version,
                                                              "run_id": uuid4()})
                    folder = self.root / f"{face}-{long_tool}"
                    folder.mkdir()
                    roles = agents.bind(RunFiles(data, manifest, folder))
                    roles = replace(roles, forecast=lambda request: snapshot.model_copy(update={"context": request.context}))
                    replies = {}
                    result = run_pipeline(roles, *initial_requests(context, manifest),
                                          observe=lambda stage, n, req, res: replies.update({stage: res}))
                    h = next(f for f in replies["geometry"].features if f.feature_id == "H05")
                    self.assertEqual((direction, entry, depth, True), (h.axis, h.center_mm, h.depth_mm, h.through))
                    self.assertFalse(replies["geometry"].requires_engineering_review)
                    if not long_tool:
                        self.assertEqual("needs_engineer", result.status)
                        self.assertIn(f"26 мм недостаточна для глубины {depth} мм", result.reason)
                        self.assertFalse(list(folder.glob("*.docx")))
                        continue
                    self.assertEqual("completed", result.status, result.reason)
                    drills = [op for op in replies["route"].operations if op.operation_code == "OP40"]
                    side_drill, = [op for op in drills if "H05" in op.feature_ids]
                    self.assertEqual(("H05",), side_drill.feature_ids)
                    self.assertIn("Переустановить", side_drill.setup)
                    self.assertIn(face, side_drill.setup)
                    card = Document(next(folder.glob("*-qc.docx")))
                    self.assertTrue(any("H05" in row.cells[1].text and "RQ-31" in row.cells[1].text
                                        for row in card.tables[0].rows))

    def test_through_hole_can_be_located_on_the_lower_rim_by_coordinate(self):
        data = self.root / "rim"
        copytree(self.data, data)
        for height, locator, valid in (
            ("0", "Ось параллельна Z", True),
            ("7", "Ось параллельна Z", False),
            ("0", "Ось параллельна Z. Центр на верхней плоскости", False),
        ):
            with self.subTest(height=height, locator=locator):
                def move_reference(rows):
                    for row in rows:
                        if row["element_id"] == "H02":
                            row.update(z_mm=height, locator=locator)
                self.edit_requirements(data, move_reference)
                geometry = self.read_geometry(data)
                self.assertEqual(not valid, geometry.requires_engineering_review)
                if valid:
                    hole = next(f for f in geometry.features if f.feature_id == "H02")
                    self.assertEqual(("Вход снизу", 0.0), (hole.side, hole.center_mm[2]))
                else:
                    self.assertIn("RQ-19", geometry.unmatched_requirement_ids)

    def test_broken_step_cannot_be_reconstructed_from_a02(self):
        data = self.root / "bad-step"
        copytree(self.data, data)
        step = data / self.manifest.files["A01"].path
        step.write_bytes(b"ISO-10303-21;\nDATA;\n")
        with self.assertRaisesRegex(ValueError, r"A01|STEP") as error:
            self.read_geometry(data)
        self.assertNotIn("установите", str(error.exception))

    def test_simplified_thread_in_a02_is_not_planned_as_a_smooth_hole(self):
        data = self.root / "thread"
        copytree(self.data, data)
        for note, review in (("Нарезать М8×1,25", True), ("Без резьбы", False)):
            with self.subTest(note=note):
                def mark_note(rows):
                    next(row for row in rows if row["requirement_id"] == "RQ-19")["note"] = note
                self.edit_requirements(data, mark_note)
                geom = self.read_geometry(data)
                self.assertEqual(review, geom.requires_engineering_review)
                self.assertEqual(review, "RQ-19" in geom.unmatched_requirement_ids)


@unittest.skipUnless(find_spec("OCP"), "Установите cnc-team[geometry] для проверки STEP.")
class SyntheticGeometryTests(unittest.TestCase):
    def test_pocket_uses_smallest_corner_and_flags_an_island_in_the_profile(self):
        from OCP.BRepAdaptor import BRepAdaptor_Curve
        from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
        from OCP.BRepFilletAPI import BRepFilletAPI_MakeFillet
        from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
        from OCP.gp import gp_Pnt
        from OCP.STEPControl import STEPControl_StepModelType, STEPControl_Writer
        from OCP.TopAbs import TopAbs_EDGE
        from OCP.TopExp import TopExp_Explorer
        from OCP.TopoDS import TopoDS
        from cnc_team.agents._step_geometry import read_step

        stock = BRepPrimAPI_MakeBox(40, 35, 10).Shape()
        pocket = BRepPrimAPI_MakeBox(gp_Pnt(6, 8, 5), 24, 18, 8).Shape()
        island = BRepPrimAPI_MakeBox(gp_Pnt(10, 12, 4), 3, 4, 10).Shape()
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "pocket.step"
            for corners, island_present, expected in ((0, False, 0), (3, False, 0),
                                                      (4, False, 2), (4, True, None)):
                with self.subTest(corners=corners, island=island_present):
                    cutter = pocket
                    if corners:
                        rounding = BRepFilletAPI_MakeFillet(pocket)
                        edges = TopExp_Explorer(pocket, TopAbs_EDGE)
                        selected = 0
                        while edges.More() and selected < corners:
                            edge = TopoDS.Edge(edges.Current())
                            curve = BRepAdaptor_Curve(edge)
                            if abs(curve.Value(curve.LastParameter()).Z() - curve.Value(curve.FirstParameter()).Z()) > 1:
                                rounding.Add(2, edge)
                                selected += 1
                            edges.Next()
                        cutter = rounding.Shape()
                    if island_present:
                        cutter = BRepAlgoAPI_Cut(cutter, island).Shape()
                    writer = STEPControl_Writer()
                    writer.Transfer(BRepAlgoAPI_Cut(stock, cutter).Shape(), STEPControl_StepModelType.STEPControl_AsIs)
                    writer.Write(str(path))
                    model = read_step(path.read_bytes())
                    pockets = [f for f in model.candidates if f.family == "pocket"]
                    if island_present:
                        self.assertFalse(pockets)
                        self.assertTrue(any("островка" in q for q in model.questions))
                    else:
                        item, = pockets
                        self.assertFalse(model.questions)
                        self.assertEqual(expected, item.min_corner_radius_mm)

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
