from datetime import datetime, timedelta, timezone
from importlib.resources import files
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

from cnc_team.agents.forecast import BoostedSurvival, ModelArtifact, _load_model, run
from cnc_team.contracts import ForecastInput, RunContext
from cnc_team.intake import build_manifest
from cnc_team.runtime import RunFiles, initial_requests
from test_intake import make_package


READINGS = ("machine_id,timestamp,state,operating_hours_h,spindle_load_pct,"
            "spindle_temp_c,vibration_rms_mm_s,warning_count\n")
EVENTS = "event_id,machine_id,started_at,ended_at,event_type\n"


def sample(machine, time, *, state="RUN", hours=1200, warnings=4):
    return f"{machine},{time.isoformat()},{state},{hours},55,76,6.2,{warnings}\n"


class ForecastTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        make_package(self.root)
        self.common = self.root / "00_Общие_материалы"
        self.now = datetime(2026, 12, 4, 9, tzinfo=timezone(timedelta(hours=3)))

    def predict(self, now, history, events="", observations=None):
        (self.common / "!A08_test.csv").write_text(READINGS + history, encoding="utf-8-sig")
        (self.common / "!A09_test.csv").write_text(EVENTS + events, encoding="utf-8-sig")
        if observations is not None:
            (self.common / "!A10_01_test.csv").write_text(READINGS + observations, encoding="utf-8-sig")
        manifest = build_manifest(self.root, part_id="NP-04", as_of=now)
        context = RunContext(run_id=uuid4(), part_id=manifest.part_id, revision="test",
                             dataset_version=manifest.dataset_version, as_of=now)
        request = initial_requests(context, manifest)[2]
        return request, run(request, files=RunFiles(self.root, manifest, self.root))

    def test_control_readings_missing_warning_and_stale_machine(self):
        history = "".join(sample(machine, self.now - timedelta(hours=108))
                          for machine in ("M01", "M02", "M03"))
        control = sample("M01", self.now, hours=430) + sample("M02", self.now, hours=480, warnings="")
        updated, result = self.predict(self.now, history, observations=control)
        self.assertIsInstance(updated, ForecastInput)
        self.assertEqual(updated.observations_file, "A10_01")
        self.assertIn("Каскад времени до отказа v2, бустинг на двух этапах", result.model_version)
        artifact, _ = _load_model()
        self.assertIsInstance(artifact.primary.survival, BoostedSurvival)
        self.assertIsInstance(artifact.physical_only.survival, BoostedSurvival)
        self.assertEqual([r.status for r in result.risks], ["estimated", "estimated", "insufficient_data"])
        self.assertIn("без счётчика", result.risks[1].reason)
        self.assertEqual(result.risks[0].probability, artifact.primary.predict((55, 76, 6.2, 4))[0])
        self.assertEqual(result.risks[1].probability, artifact.physical_only.predict((55, 76, 6.2))[0])
        self.assertIsNone(result.risks[2].probability)
        self.assertTrue(any("108 ч" in note for note in result.data_notes))
        self.assertTrue(any("уменьшилась" in note for note in result.data_notes))

    def test_active_failure_and_future_events(self):
        history = sample("M01", self.now) + sample("M02", self.now, state="FAILURE")
        start = self.now - timedelta(hours=2)
        end = self.now + timedelta(hours=3)
        active = f"E1,M01,{start.isoformat()},{end.isoformat()},FAILURE\n"
        _, result = self.predict(self.now, history, active)
        self.assertEqual([r.status for r in result.risks], ["active_failure", "active_failure", "insufficient_data"])
        self.assertIn("E1", result.risks[0].reason)
        self.assertIsNone(result.risks[0].probability)

    def test_load_selected_artifact_without_warning_model(self):
        baseline = ModelArtifact.model_validate_json(
            files("cnc_team.agents").joinpath("forecast_model.json").read_bytes())
        artifact = baseline.model_copy(update={"primary": None, "metrics": None, "max_depth": 3})
        path = self.root / "custom-model.json"
        path.write_text(artifact.model_dump_json(), encoding="utf-8")
        with patch.dict("os.environ", {"CNC_FORECAST_MODEL": str(path)}):
            _, result = self.predict(self.now, sample("M01", self.now))
        self.assertIn("глубина 3", result.model_version)
        self.assertEqual(result.risks[0].probability, artifact.physical_only.score((55, 76, 6.2)))
        self.assertNotIn("warning_count", result.feature_names)

    def test_clock_shift_invariance_and_future_edit(self):
        def calculate(time, future_warnings):
            history = sample("M01", time) + sample("M02", time - timedelta(hours=3))
            future = time + timedelta(hours=3)
            history += sample("M01", future, state="FAILURE", warnings=future_warnings)
            event = f"E1,M01,{future.isoformat()},,FAILURE\n"
            result = self.predict(time, history, event)[1]
            self.assertEqual([r.status for r in result.risks], ["estimated", "estimated", "insufficient_data"])
            return [(risk.status, risk.probability) for risk in result.risks]

        baseline = calculate(self.now, 1)
        self.assertEqual(baseline, calculate(self.now, 10))
        for hours in (9, 24):
            self.assertEqual(baseline, calculate(self.now + timedelta(hours=hours), 1))
