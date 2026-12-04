"""Выбор рабочего места по допускам, доступности и прогнозу."""
import json
from pathlib import Path
import unittest

from cnc_team.agents._stations import StationProblem, choose_station
from cnc_team.contracts import RouteInput


class StationTests(unittest.TestCase):
    def setUp(self):
        folder = Path(__file__).resolve().parents[1] / "examples" / "np04-review"
        raw = json.loads((folder / "04-review-in.json").read_bytes())
        self.input = {k: raw[k] for k in ("context", "job", "rules", "geometry", "equipment_file", "operations_file")}
        self.input["forecast"] = json.loads((folder / "06-forecast-out.json").read_bytes())
        self.op = dict(operation_id="OP30", operation_name="Обработка верхнего кармана",
                       method="Фрезерование", machine_ids="M02|M01")
        self.machines = {s: dict(available="yes", operation_ids="OP30|OP40",
                                 capacity_x_mm="310", capacity_y_mm="210", capacity_z_mm="190",
                                 positioning_limit_mm="0.010") for s in ("M01", "M02", "M03")}
        self.machines["M03"]["operation_ids"] = "OP40"

    def choose(self, features=("P01",), excluded=(), previous_station=None):
        req = RouteInput.model_validate(self.input)
        return choose_station(req, self.op, self.machines, features,
                              excluded=set(excluded), previous_station=previous_station)

    def risk(self, station, score=None, status="estimated"):
        for risk in self.input["forecast"]["risks"]:
            if risk["machine_id"] == station:
                risk.update(probability=score, status=status, reason="учебный сценарий")

    def test_risk_alone_changing_preferred_machine_and_evidence(self):
        self.assertEqual("M01", self.choose()[0])
        self.risk("M01", 0.25)
        selected, rationale, refs = self.choose()
        self.assertEqual("M02", selected)
        self.assertIn("M01 — 0,25", rationale)
        self.assertTrue({"A04", "A05_01", "A05_02", "A08", "A09"} <= {ref.file_id for ref in refs})

    def test_unsupported_machine_with_best_risk_excluded_before_comparison(self):
        self.risk("M03", 0.0)
        self.op["machine_ids"] += "|M03"
        self.assertEqual("M01", self.choose()[0])
        self.op.update(operation_id="OP40", operation_name="Сверление отверстий", method="Сверление")
        self.assertEqual("M03", self.choose(("H01",))[0])

    def test_exclusions_and_active_failure(self):
        self.input["unavailable_machine_ids"] = ["M01"]
        self.assertEqual("M02", self.choose()[0])
        with self.assertRaises(StationProblem) as rejected:
            self.choose(excluded={"M02"})
        self.assertEqual("blocked", rejected.exception.status)
        self.risk("M02", status="active_failure")
        with self.assertRaises(StationProblem) as broken:
            self.choose()
        self.assertIn("действующий отказ", broken.exception.issue.message)
        self.assertEqual("blocked", broken.exception.status)

    def test_equality_missing_threshold_and_missing_observations_require_engineer(self):
        self.risk("M02", status="insufficient_data")
        self.risk("M01", 0.5)
        with self.assertRaises(StationProblem) as high:
            self.choose()
        self.assertEqual("needs_engineer", high.exception.status)
        self.assertIn("порога 0,5", high.exception.issue.message)
        self.risk("M01", 0.01)
        self.assertEqual("M01", self.choose()[0])
        self.input["forecast"]["alert_threshold"] = None
        with self.assertRaises(StationProblem) as missing:
            self.choose()
        self.assertEqual("needs_engineer", missing.exception.status)

    def test_tie_keeps_previous_station_and_checks_capacity_and_accuracy(self):
        self.risk("M01", 0.01)
        self.risk("M02", 0.01)
        self.assertEqual("M02", self.choose(previous_station="M02")[0])
        self.machines["M02"]["capacity_x_mm"] = "10"
        self.assertEqual("M01", self.choose(previous_station="M02")[0])
        self.machines["M01"]["positioning_limit_mm"] = "1"
        with self.assertRaises(StationProblem) as error:
            self.choose()
        self.assertEqual("blocked", error.exception.status)

    def test_metrology_without_machine_risk(self):
        self.op.update(operation_id="OP80", operation_name="Итоговый контроль",
                       method="Технический контроль", machine_ids="Q01")
        self.machines["Q01"] = dict(self.machines["M01"], operation_ids="OP80")
        selected, rationale, refs = self.choose()
        self.assertEqual("Q01", selected)
        self.assertNotIn("риск", rationale)
        self.assertNotIn("A08", {ref.file_id for ref in refs})
