"""Маршрут определяется по входным элементам и действующей редакции справочников."""
import json
from pathlib import Path
import unittest

from cnc_team.agents._plan_steps import PlanProblem, plan_steps
from cnc_team.contracts import RouteInput


class PlanStepsTests(unittest.TestCase):
    def setUp(self):
        folder = Path(__file__).resolve().parents[1] / "examples/np04-review"
        source = json.loads((folder / "04-review-in.json").read_bytes())
        self.data = {k: source[k] for k in ("job", "context", "geometry", "rules", "equipment_file", "operations_file")}
        self.data["forecast"] = json.loads((folder / "06-forecast-out.json").read_bytes())
        self.geom = self.data["geometry"]
        self.hole, = [f for f in self.geom["features"] if f["feature_id"] == "H04"]
        self.geom["features"] = [self.hole]
        self.hole["feature_id"] = "Отверстие-17"
        self.geom["requirements"] = [r for r in self.geom["requirements"] if r["feature_id"] == "H04"]
        for rq in self.geom["requirements"]:
            rq["feature_id"] = self.hole["feature_id"]
        self.operations, self.transitions, self.resources = {}, {}, {}
        for op, name, method, tool, diameter in (
            ("OP92", "Подготовка под развёртывание", "Сверление", "DR-9", "9,8"),
            ("OP93", "Чистовая обработка", "Развёртывание", "REAM", "10"),
            ("D", "Сверление Ø6,6", "Сверление", "DR-6", "6,6"),
            ("B", "Нижняя ступень", "Фрезерование", None, None),
            ("K", "Обработка кармана", "Фрезерование", None, None),
            ("E", "Снятие заусенцев", "Зачистка", None, None),
            ("I", "Итоговый контроль", "Технический контроль", None, None),
        ):
            self.operations[op] = dict(operation_name=name, method=method, control="Диаметр и Ra" if op == "OP93" else "Диаметр",
                                       note="После OP92" if op == "OP93" else "", transition_ids=op + "-t",
                                       measurement_ids="INS-04|INS-05" if op == "OP93" else "INS-03")
            if tool:
                self.transitions[op + "-t"] = dict(transition_id=op + "-t", operation_id=op, tool_id=tool,
                                                   action="Сверлить сквозное отверстие" if op == "D" else name)
                self.resources[tool] = dict(diameter_mm=diameter)

    def plan(self):
        return plan_steps(RouteInput.model_validate(self.data), self.operations, self.transitions, self.resources)

    def test_reamer_and_pilot_follow_current_geometry_and_catalog(self):
        steps = self.plan()
        self.assertEqual(["OP92", "OP93", "E", "I"], [s.code for s in steps])
        self.assertEqual(("Отверстие-17",), steps[1].feature_ids)
        self.assertIn(("A06_01", "REAM"), {(r.file_id, r.locator) for r in steps[1].sources})
        self.assertTrue(any(r.file_id == "A02" for r in steps[1].sources))

    def test_direct_drilling_when_diameter_and_requirement_change(self):
        self.hole["diameter_mm"] = 6.6
        diameter, = [r for r in self.geom["requirements"] if r["parameter"].casefold() == "диаметр"]
        diameter.update(nominal=6.6, lower=6.5, upper=6.7, instrument_id="INS-03")
        self.geom["requirements"] = [diameter]
        self.assertEqual(["D", "E", "I"], [step.code for step in self.plan()])
        self.hole["through"] = False
        with self.assertRaises(PlanProblem) as error:
            self.plan()
        self.assertEqual("blocked", error.exception.status)
        self.assertIn("глухое отверстие Ø6.6 мм", error.exception.issue.message)

    def test_blind_precision_hole_needs_a_supported_finish_and_pilot(self):
        self.hole["through"] = False
        self.operations["OP93"]["note"] += ". Для глухих отверстий."
        with self.assertRaises(PlanProblem):
            self.plan()
        self.operations["OP92"]["note"] = "Подготовить глухое отверстие с местом для захода развёртки."
        self.assertEqual(["OP92", "OP93", "E", "I"], [step.code for step in self.plan()])

    def test_coaxial_step_adds_lower_setup_and_requires_shared_axis(self):
        step = dict(self.hole, feature_id="Ступень-9", kind="Цилиндрическая ступень", side="Снизу",
                    through=False, diameter_mm=18, depth_mm=3)
        self.geom["features"].append(step)
        result = self.plan()
        self.assertEqual(["OP92", "OP93", "B", "E", "I"], [s.code for s in result])
        self.assertEqual(("Ступень-9", "Отверстие-17"), result[2].feature_ids)
        self.assertIn("снизу", result[2].setup)
        step["center_mm"] = [80, 40, 3]
        with self.assertRaises(PlanProblem) as error:
            self.plan()
        self.assertEqual("AMBIGUOUS_AXIS", error.exception.issue.code)

    def test_new_pocket_precedes_the_hole_without_editing_the_plan(self):
        self.geom["features"].append(dict(feature_id="К-2", kind="Карман", side="Открыт сверху",
                                          source=self.hole["source"], depth_mm=3, dimensions_mm=(9, 16)))
        self.assertEqual("K", self.plan()[0].code)

    def test_counterbore_uses_only_catalog_operations_for_the_requested_side(self):
        step = dict(self.hole, feature_id="CB2", kind="Цековка", side="Вход сверху",
                    through=False, diameter_mm=18, depth_mm=3)
        self.geom["features"].append(step)
        with self.assertRaises(PlanProblem) as missing:
            self.plan()
        self.assertEqual("blocked", missing.exception.status)
        self.operations["UP"] = dict(self.operations["B"], operation_name="Верхняя ступень", transition_ids="UP-t")
        self.transitions["UP-t"] = dict(transition_id="UP-t", action="Обработать верхнюю ступень.")
        self.transitions["B-t"] = dict(transition_id="B-t", action="Подвести инструмент к поверхности A.")
        for side, expected in (("Вход сверху", "UP"), ("Вход снизу", "B")):
            with self.subTest(side=side):
                step["side"] = side
                selected, = [item for item in self.plan() if "CB2" in item.feature_ids and item.code in ("UP", "B")]
                self.assertEqual(expected, selected.code)

    def test_unknown_geometry_requests_engineer(self):
        self.hole["kind"] = "Ласточкин хвост"
        with self.assertRaises(PlanProblem) as error:
            self.plan()
        self.assertEqual(("needs_engineer", "UNKNOWN_FEATURE_KIND"), (error.exception.status, error.exception.issue.code))
