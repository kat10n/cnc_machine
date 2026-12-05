"""Самостоятельные проверки переноса допусков A02 и применимости средств контроля."""
import json
from pathlib import Path
import unittest

from cnc_team.agents._inspection import plan_inspections
from cnc_team.agents.review import _with_issues
from cnc_team.contracts import ReviewInput


class InspectionTests(unittest.TestCase):
    def setUp(self):
        example = Path(__file__).resolve().parents[1] / "examples" / "np04" / "05-export-in.json"
        data = json.loads(example.read_text(encoding="utf-8"))
        self.input = {key: data[key] for key in ("context", "job", "rules", "geometry", "route")}
        self.input.update(equipment_file="A05_01", operations_file="A05_02", transitions_file="A05_03",
                          resources_file="A06_01", cutting_file="A06_02")
        geometry = self.input["geometry"]
        geometry["requirements"] = [r for r in geometry["requirements"] if r["requirement_id"] in ("RQ-25", "RQ-28")]
        common = dict(part_id="NP-04", element_id="H04", reference_bases="", locator="Внутренняя поверхность")
        self.rows = {
            "RQ-25": dict(common, parameter="Диаметр", nominal_or_limit="10", lower_deviation="0",
                          upper_deviation="0,015", unit="mm", measurement_id="INS-04"),
            "RQ-28": dict(common, parameter="Ra_макс", nominal_or_limit="1,6", lower_deviation="",
                          upper_deviation="", unit="um", measurement_id="INS-05"),
        }
        self.machines = {"Q01": {"available": "yes"}}
        self.operations = {"OP80": {"method": "Технический контроль", "measurement_ids": "INS-04|INS-05"}}
        self.resources = {
            "INS-04": dict(category="Средство измерений", description="Нутромер 8…12 мм", machine_ids="Q01", note=""),
            "INS-05": dict(category="Средство измерений", description="Профилометр Ra 0,05…10 мкм",
                           machine_ids="Q01", note="Щуп для плоскостей и отверстий ≥8 мм"),
        }

    def plan(self):
        return plan_inspections(ReviewInput.model_validate(self.input), self.machines, self.operations,
                                self.resources, self.rows)

    def test_absolute_limits_and_pending_measurements(self):
        checks, issues = self.plan()
        self.assertEqual([], issues)
        self.assertEqual([(10, 10.015, "mm"), (None, 1.6, "um")],
                         [(c.lower, c.upper, c.unit) for c in checks])
        self.assertEqual({"Подлежит измерению"}, {c.conclusion for c in checks})
        self.assertEqual({"100"}, {c.operation_number for c in checks})

    def test_uncertainty_interval_wider_than_diameter_limits_requires_engineer(self):
        # В этом испытании A06 явно задаёт погрешность прибора. Поле RQ-25
        # от 10,000 до 10,015 мм имеет ширину 0,015 мм и несимметрично номиналу.
        self.resources["INS-04"]["note"] = "Расширенная погрешность в учебном примере 0.008 мм."
        checks, issues = self.plan()
        self.assertEqual(["RQ-28"], [check.requirement_id for check in checks])
        self.assertEqual([("INSPECTION_UNCERTAINTY", "100", "A06_01", "INS-04")],
                         [(i.code, i.operation_number, i.source.file_id, i.source.locator) for i in issues])
        self.assertIn("RQ-25", issues[0].message)
        self.assertEqual("needs_engineer", _with_issues(ReviewInput.model_validate(self.input), issues).status)

    def test_uncertainty_interval_exactly_fits_diameter_limits(self):
        self.resources["INS-04"]["note"] = "Расширенная погрешность в учебном примере 0,0075 мм."
        checks, issues = self.plan()
        self.assertEqual([], issues)
        self.assertIn("RQ-25", [check.requirement_id for check in checks])

    def test_gauge_graduation_is_not_its_expanded_uncertainty(self):
        self.resources["INS-04"]["description"] += ", шаг 0.01 мм"
        checks, issues = self.plan()
        self.assertEqual([], issues)
        self.assertIn("RQ-25", [check.requirement_id for check in checks])

    def test_graduation_wider_than_field_requires_an_engineer(self):
        for graduation in ("шаг 0,1 мм", "цена деления 100 мкм"):
            with self.subTest(graduation=graduation):
                self.resources["INS-04"]["note"] = graduation
                checks, issues = self.plan()
                self.assertEqual(["RQ-28"], [c.requirement_id for c in checks])
                issue, = issues
                self.assertEqual(("INSPECTION_RESOLUTION", "A06_01", "INS-04"),
                                 (issue.code, issue.source.file_id, issue.source.locator))
                for value in ("RQ-25", "0,1 мм", "0,015 мм"):
                    self.assertIn(value, issue.message)
                self.assertEqual("needs_engineer", _with_issues(ReviewInput.model_validate(self.input), issues).status)
        self.resources["INS-04"]["note"] = "Шаг 15 мкм"
        self.assertEqual([], self.plan()[1])

    def test_mismatch_in_sources_goes_to_engineer(self):
        self.rows["RQ-25"]["upper_deviation"] = "0,15"
        checks, issues = self.plan()
        self.assertEqual(["RQ-28"], [c.requirement_id for c in checks])
        self.assertEqual([("A02_MISMATCH", "A02", "RQ-25")],
                         [(i.code, i.source.file_id, i.source.locator) for i in issues])

    def test_missing_requirement_needs_explicit_fragment_scope(self):
        self.input["geometry"]["requirements"].pop()
        _, issues = self.plan()
        self.assertEqual(["A02_INCOMPLETE"], [i.code for i in issues])
        self.input["requirement_scope"] = "fixture_fragment"
        checks, issues = self.plan()
        self.assertEqual([], issues)
        self.assertEqual(["RQ-25"], [c.requirement_id for c in checks])

    def test_inaccessible_probe_and_gauge_span(self):
        self.resources["INS-04"]["description"] = "Нутромер 10,5…12 мм"
        self.resources["INS-05"]["note"] = "Щуп для отверстий ≥12 мм"
        checks, issues = self.plan()
        self.assertEqual([], checks)
        self.assertEqual([("INSPECTION_RANGE", "INS-04"), ("INSPECTION_RANGE", "INS-05")],
                         [(i.code, i.source.locator) for i in issues])

    def test_unknown_range_and_unconfirmed_method_do_not_issue_inspections(self):
        self.resources["INS-04"]["description"] = "Нутромер"
        self.resources["INS-05"]["description"] = "Датчик 0,05…10 мкм"
        checks, issues = self.plan()
        self.assertEqual([], checks)
        self.assertEqual(["INSPECTION_RANGE", "INSPECTION_METHOD"], [i.code for i in issues])

    def test_requests_reassignment_if_station_lacks_prescribed_instrument(self):
        self.resources["INS-04"]["machine_ids"] = "M02"
        checks, issues = self.plan()
        self.assertEqual(["RQ-28"], [c.requirement_id for c in checks])
        self.assertEqual([("INSPECTION_ASSIGNMENT", "100")], [(i.code, i.operation_number) for i in issues])

    def test_step_diameter_disagrees_with_unchanged_a02(self):
        hole = next(f for f in self.input["geometry"]["features"] if f["feature_id"] == "H04")
        hole["diameter_mm"] = 10.02
        checks, issues = self.plan()
        self.assertEqual(["RQ-28"], [c.requirement_id for c in checks])
        self.assertEqual([("GEOMETRY_A02_MISMATCH", "A02", "RQ-25")],
                         [(i.code, i.source.file_id, i.source.locator) for i in issues])

    def test_counterbore_dimensions_use_cmm_and_match_the_step_model(self):
        geometry = self.input["geometry"]
        feature = next(item for item in geometry["features"] if item["feature_id"] == "H04")
        feature.update(kind="Цековка со ступенью", side="Вход снизу", diameter_mm=13, depth_mm=3, through=False)
        requirement = next(item for item in geometry["requirements"] if item["requirement_id"] == "RQ-25")
        self.resources["INS-03"] = dict(self.resources["INS-04"],
                                       description="Координатно-измерительная машина 250×230×190 мм")
        self.operations["OP80"]["measurement_ids"] += "|INS-03"
        for parameter, nominal, field in (("Диаметр ступени", 13, "diameter_mm"),
                                          ("Глубина ступени", 3, "depth_mm")):
            with self.subTest(parameter=parameter):
                requirement.update(parameter=parameter, nominal=nominal, lower=nominal - .1,
                                   upper=nominal + .1, instrument_id="INS-03")
                self.rows["RQ-25"].update(parameter=parameter, nominal_or_limit=str(nominal),
                                          lower_deviation="-0.1", upper_deviation="0.1", measurement_id="INS-03")
                checks, issues = self.plan()
                self.assertEqual([], issues)
                self.assertIn("КИМ", next(c.method for c in checks if c.requirement_id == "RQ-25"))
                feature[field] = nominal + .2
                _, issues = self.plan()
                self.assertEqual(["GEOMETRY_A02_MISMATCH"], [issue.code for issue in issues])
                feature[field] = nominal

    def test_step_axis_coordinate_outside_its_own_tolerance(self):
        geometry = self.input["geometry"]
        diameter = geometry["requirements"][0]
        geometry["requirements"].append(dict(diameter, requirement_id="RQ-X", parameter="X оси",
                                            nominal=93.0, lower=92.9, upper=93.1,
                                            instrument_id="INS-03", datum_ids=["B"]))
        self.rows["RQ-X"] = dict(self.rows["RQ-25"], parameter="X_оси", nominal_or_limit="93",
                                 lower_deviation="-0.1", upper_deviation="0.1",
                                 reference_bases="B", measurement_id="INS-03")
        self.resources["INS-03"] = dict(self.resources["INS-04"], description="Координатно-измерительная машина 250×230×190 мм")
        self.operations["OP80"]["measurement_ids"] += "|INS-03"
        hole = next(f for f in geometry["features"] if f["feature_id"] == "H04")
        hole["center_mm"][0] = 93.1
        _, issues = self.plan()
        self.assertEqual([], issues)
        hole["center_mm"][0] = 93.12
        _, issues = self.plan()
        self.assertEqual([("GEOMETRY_A02_MISMATCH", "RQ-X")], [(i.code, i.source.locator) for i in issues])
