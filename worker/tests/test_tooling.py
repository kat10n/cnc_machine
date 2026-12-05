from pathlib import Path
import unittest

from cnc_team.agents._tooling import ToolingIssue, select_transition
from cnc_team.contracts import ReviewInput


EXAMPLE = Path(__file__).resolve().parents[1] / "examples/np04-review/04-review-in.json"


class ToolSelectionTests(unittest.TestCase):
    """Малый каталог той же структуры позволяет отдельно менять ограничения."""

    def setUp(self):
        self.request = ReviewInput.model_validate_json(EXAMPLE.read_bytes())
        self.op = next(op for op in self.request.route.operations if op.operation_code == "OP60")
        self.row = dict(transition_id="P60A", operation_id="OP60", action="Развернуть отверстие",
                        tool_id="T05", fixture_ids="FX02", cutting_resource_id="RES_REAM")
        self.station = dict(machine_id="M01", max_spindle_rpm="9000", max_feed_mm_min="3800")
        self.resources = {
            "T05": dict(resource_id="T05", category="Режущий инструмент", machine_ids="M01|M02",
                        description="Машинная развёртка Ø10", diameter_mm="10", work_length_mm="25"),
            "AH01": dict(category="Вспомогательный инструмент", machine_ids="M01|M02",
                         note="Для T02, T03, T04 и T05 согласно переходу"),
            "FX02": dict(category="Приспособление", machine_ids="M01|M02", description="Плита с прижимами"),
        }
        self.modes = {"RES_REAM": dict(cutting_resource_id="RES_REAM", material="EN AW-6082 T6",
                                       tool_id="T05", machine_ids="M01|M02", n_min_rpm="800",
                                       n_max_rpm="1600", feed_min_mm_min="75", feed_max_mm_min="180",
                                       ap_min_mm="", ap_max_mm="")}

    def select(self):
        return select_transition(self.op, self.row, self.station, self.resources, self.modes, self.request)

    def check_issue(self, code):
        with self.assertRaises(ToolingIssue) as caught:
            self.select()
        self.assertEqual(code, caught.exception.code)

    def test_machine_caps_reduce_both_mode_intervals(self):
        self.station.update(max_spindle_rpm="1200", max_feed_mm_min="125")
        transition = self.select()
        self.assertEqual((1000, 100, None), (transition.spindle_rpm, transition.feed_mm_min,
                                             transition.depth_mm))
        self.assertEqual(("T05", "AH01", "FX02"), (transition.tool_id, transition.holder_id,
                                                   transition.fixture_id))

    def test_empty_feed_intersection_and_wrong_material(self):
        self.station["max_feed_mm_min"] = "74"
        self.check_issue("MACHINE_LIMIT")
        self.station["max_feed_mm_min"] = "3800"
        self.modes["RES_REAM"]["material"] = "Сталь 45"
        self.check_issue("INCOMPATIBLE_MODE")

    def test_holder_must_accept_the_exact_tool_on_this_machine(self):
        self.resources["AH01"]["note"] = "Для T050"
        self.check_issue("NO_HOLDER")
        self.resources["AH01"].update(note="Для T05", machine_ids="M02")
        self.check_issue("NO_HOLDER")

    def test_unavailable_fixture_is_not_selected(self):
        self.resources["FX02"]["available"] = "no"
        self.check_issue("NO_FIXTURE")

    def test_reamer_must_fit_and_allow_exit_from_through_hole(self):
        self.resources["T05"]["diameter_mm"] = "12"
        self.check_issue("TOOL_GEOMETRY")
        self.resources["T05"].update(diameter_mm="10", work_length_mm="15")
        self.check_issue("TOOL_GEOMETRY")

    def test_axial_reach_includes_the_counterbore_cut_later(self):
        hole = next(f for f in self.request.geometry.features if f.feature_id in self.op.feature_ids)
        hole = hole.model_copy(update={"depth_mm": 12.0})
        x, y, _ = hole.center_mm
        step = hole.model_copy(update={"feature_id": "CB1", "kind": "Цилиндрическая ступень",
            "side": "Вход снизу", "center_mm": (x, y, 0.0), "diameter_mm": 14.0, "through": False, "depth_mm": 3.0})
        geom = self.request.geometry.model_copy(update={"features": (hole, step)})
        self.request = self.request.model_copy(update={"geometry": geom})
        self.assertIn("глубина 15 мм", self.select().description)
        self.resources["T05"]["work_length_mm"] = "13"
        self.check_issue("TOOL_GEOMETRY")

    def test_pocket_without_a_drawing_radius_still_uses_its_step_profile(self):
        p = next(f for f in self.request.geometry.features if f.feature_id == "P01")
        self.op = next(op for op in self.request.route.operations if op.operation_code == "OP30")
        self.row.update(operation_id="OP30", transition_id="P30B", action="Обработать стенки кармана", tool_id="T02")
        self.resources["T02"] = dict(self.resources["T05"], resource_id="T02", description="Концевая фреза",
                                     diameter_mm="8")
        self.modes["RES_REAM"]["tool_id"] = "T02"
        for radius in (0.0, 2.0, 5.0):
            with self.subTest(radius=radius):
                feature = p.model_copy(update={"min_corner_radius_mm": radius})
                geom = self.request.geometry.model_copy(update={"features": (feature,), "requirements": ()})
                self.request = self.request.model_copy(update={"geometry": geom})
                if radius < 4:
                    self.check_issue("TOOL_GEOMETRY")
                else:
                    self.assertEqual("T02", self.select().tool_id)

    def test_manual_deburring_keeps_plate_setup_and_empty_cutting_values(self):
        self.op = next(op for op in self.request.route.operations if op.operation_code == "OP75")
        self.row.update(transition_id="P75A", operation_id="OP75", action="Снять заусенцы",
                        tool_id="T06", fixture_ids="FX01|FX02", cutting_resource_id="")
        self.resources["FX01"] = dict(category="Приспособление", machine_ids="M01", description="Тиски")
        self.resources["T06"] = dict(category="Ручной инструмент", machine_ids="M01")
        transition = self.select()
        self.assertEqual("FX02", transition.fixture_id)
        self.assertEqual("T06", transition.tool_id)
        self.assertTrue(all(getattr(transition, attr) is None for attr in
                            ("holder_id", "mode_id", "spindle_rpm", "feed_mm_min", "depth_mm")))

    def test_single_fixture_must_match_named_setup(self):
        for setup in ("Закрепить в тисках.", "Установ — тиски."):
            with self.subTest(setup=setup):
                self.op = self.op.model_copy(update={"setup": setup})
                self.check_issue("NO_FIXTURE")
        for setup in ("Закрепить на плите.", "Установ — плита.", "Проверить натиск пружины."):
            with self.subTest(setup=setup):
                self.op = self.op.model_copy(update={"setup": setup})
                self.assertEqual(self.select().fixture_id, "FX02")

    def test_counterbore_cutter_uses_step_depth_and_only_references_through_hole_axis(self):
        hole = next(f for f in self.request.geometry.features if f.feature_id == "H01")
        step = hole.model_copy(update={"feature_id": "CB1", "kind": "Цилиндрическая ступень",
                                       "diameter_mm": 13.0, "depth_mm": 3.0, "through": False})
        self.op = self.op.model_copy(update={"operation_code": "OP70", "feature_ids": ("Ось-17", "CB1")})
        self.row.update(operation_id="OP70", transition_id="P70B", action="Обработать ступень со стороны A с привязкой к оси H01",
                        tool_id="T02", cutting_resource_id="RES_CB")
        self.resources["T02"] = dict(resource_id="T02", category="Режущий инструмент", machine_ids="M01",
                                     description="Концевая фреза Ø8", diameter_mm="8", work_length_mm="5")
        self.modes["RES_CB"] = dict(self.modes["RES_REAM"], cutting_resource_id="RES_CB",
                                    tool_id="T02", ap_min_mm="0.5", ap_max_mm="1.5")
        for reference_depth in (15.0, 0.25):
            with self.subTest(reference_depth=reference_depth):
                reference = hole.model_copy(update={"feature_id": "Ось-17", "depth_mm": reference_depth})
                geometry = self.request.geometry.model_copy(update={"features": (step, reference)})
                self.request = self.request.model_copy(update={"geometry": geometry})
                selected = self.select()
                self.assertEqual(selected.depth_mm, 1)
                self.assertIn("CB1", selected.description)
                self.assertIn("Привязка к оси Ось-17", selected.description)
                self.assertNotIn("H01", selected.description)
                self.assertIn(("A05_03", "P70B"), {(r.file_id, r.locator) for r in selected.sources})
        self.op = self.op.model_copy(update={"feature_ids": ("Ось-17",)})
        self.check_issue("MISSING_TARGET")

    def test_ledge_card_uses_assigned_feature_name(self):
        ledge = next(f for f in self.request.geometry.features if f.feature_id == "S01")
        ledge = ledge.model_copy(update={"feature_id": "Уступ-21"})
        geometry = self.request.geometry.model_copy(update={"features": (ledge,)})
        self.request = self.request.model_copy(update={"geometry": geometry})
        self.op = self.op.model_copy(update={"operation_code": "OP25", "feature_ids": (ledge.feature_id,)})
        self.row.update(operation_id="OP25", transition_id="P25A",
                        action="Обработать плоскость и стенку продольного уступа S01",
                        tool_id="T02", cutting_resource_id="RES_CONT")
        self.resources["T02"] = dict(resource_id="T02", category="Режущий инструмент", machine_ids="M01",
                                     description="Концевая фреза Ø8", diameter_mm="8", work_length_mm="23")
        self.modes["RES_CONT"] = dict(self.modes["RES_REAM"], cutting_resource_id="RES_CONT",
                                      tool_id="T02", ap_min_mm="0.5", ap_max_mm="2")
        selected = self.select()
        self.assertIn("Уступ-21", selected.description)
        self.assertNotIn("S01", selected.description)
        self.assertIn(ledge.source, selected.sources)
