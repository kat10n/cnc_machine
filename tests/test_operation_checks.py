"""Регрессии проверки последовательности и оборудования, без внешнего комплекта A01–A09."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from cnc_team.agents._operation_checks import ENGINEER_CODES, check_operations
from cnc_team.contracts import ReviewInput
from cnc_team.example import run_example


class OperationChecksTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            run_example(root)
            cls.payload = (root / "04-review-attempt-02-in.json").read_bytes()

    def setUp(self):
        self.request = ReviewInput.model_validate_json(self.payload).model_dump()
        self.route = self.request["route"]
        self.rows = list(self.route["operations"])
        self.route["operations"] = self.rows
        # У пробной редакции A05 свой код подготовительного сверления.
        self.rows[0]["operation_code"] = "OP57"
        self.operations = {}
        self.transitions = {}
        self.machines = {}
        for code, method, name, station in [
            ("OP57", "Сверление", "Подготовка отверстия под развёртывание", "M01"),
            ("OP60", "Развёртывание", "Чистовая обработка отверстия", "M01"),
            ("OP15", "Транспортирование", "Перемещение", "LOG01"),
            ("OP80", "Технический контроль", "Итоговый контроль", "Q01"),
        ]:
            transition_id = f"P-{code}"
            self.operations[code] = {"method": method, "operation_name": name, "machine_ids": station,
                                     "transition_ids": transition_id, "note": "После OP57" if code == "OP60" else ""}
            self.transitions[transition_id] = {"operation_id": code}
            machine = self.machines.setdefault(station, dict(available="yes", operation_ids="",
                capacity_x_mm="300", capacity_y_mm="200", capacity_z_mm="250", positioning_limit_mm="0.01"))
            machine["operation_ids"] = "|".join(filter(None, (machine["operation_ids"], code)))

    def issues(self):
        return check_operations(ReviewInput.model_validate(self.request), self.machines,
                                self.operations, self.transitions)

    def test_valid_route_uses_prerequisite_from_current_catalog(self):
        self.assertEqual([], self.issues())

    def test_rejected_reaming_names_operation_and_source(self):
        self.rows.pop(0)
        self.rows[0]["depends_on"] = ()
        issue, = self.issues()
        self.assertEqual(("MISSING_PREDRILL", "020", "A05_02", "OP60"),
                         (issue.code, issue.operation_number, issue.source.file_id, issue.source.locator))
        self.assertIn("OP57", issue.message)

    def test_predrilling_a_different_axis_does_not_prepare_this_hole(self):
        geometry = self.request["geometry"]
        hole, = geometry["features"]
        geometry["features"] = (hole, dict(hole, feature_id="Другой", center_mm=(70, 45, 15)))
        self.rows[0]["feature_ids"] = ("Другой",)
        self.assertIn(("MISSING_PREDRILL", "020"), [(q.code, q.operation_number) for q in self.issues()])

    def test_machine_and_operation_must_authorize_each_other(self):
        self.machines["M01"]["operation_ids"] = "OP57"
        issue, = self.issues()
        self.assertEqual(("MACHINE_OPERATION_MISMATCH", "020"), (issue.code, issue.operation_number))

    def test_same_axis_does_not_confirm_access_from_other_side(self):
        self.rows[1]["setup"] = "Установ на плите, доступ снизу."
        self.assertIn(("WRONG_ACCESS_SIDE", "020"), [(q.code, q.operation_number) for q in self.issues()])

    def test_station_change_needs_transfer(self):
        self.rows.pop(2)
        self.rows[-1]["depends_on"] = ("020",)
        issue, = self.issues()
        self.assertEqual(("MISSING_TRANSFER", "040"), (issue.code, issue.operation_number))

    def test_unclassified_shape_needs_engineer(self):
        self.request["geometry"]["features"][0]["kind"] = "Неопределённая грань"
        issues = self.issues()
        self.assertTrue(issues)
        self.assertTrue(all(q.code == "UNKNOWN_FEATURE_KIND" and q.code in ENGINEER_CODES for q in issues))


if __name__ == "__main__":
    unittest.main()
