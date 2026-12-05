from datetime import datetime, timedelta, timezone
import unittest

from cnc_team.agents._forecast_data import Failure
from cnc_team.agents._forecast_survival import HOURS, DiscreteSurvival
from cnc_team.agents.forecast import BoostedSurvival, BoostedTrees, CascadeModel
from cnc_team.evaluate_forecast import summarize
from cnc_team.train_forecast_cascade import Landmark, _observed_intervals


class ForecastCascadeTest(unittest.TestCase):
    def test_censoring_excludes_failure_after_training_cut(self):
        time = datetime(2026, 11, 1, tzinfo=timezone.utc)
        failure = Failure("E1", "M01", time + timedelta(hours=48), None)
        row = Landmark("M01", time, failure.start, (40.0,), (failure,))
        duration, event = row.outcome(time + timedelta(hours=36))
        self.assertEqual(duration, 36)
        self.assertIsNone(event)
        self.assertEqual(list(_observed_intervals(duration, event)), [(i, 0) for i in range(6)])
        duration, event = row.outcome(failure.start)
        self.assertEqual(event, failure)
        self.assertEqual(list(_observed_intervals(duration, event))[-1], (7, 1))

    def test_classifier_uses_stage1_estimate(self):
        survival = DiscreteSurvival(weights=(1.0,), interval_logits=(0.0,) * len(HOURS))
        classifier = BoostedTrees(feature_count=3, initial_logit=0,
                                  trees=(((1, 20.0, 1, 2), 2.0, -2.0),))
        model = CascadeModel(survival=survival, classifier=classifier)
        high, short = model.predict((3.0,))
        low, long = model.predict((-3.0,))
        self.assertLess(short, 20)
        self.assertGreater(long, 20)
        self.assertGreater(high, 0.5)
        self.assertLess(low, 0.5)

    def test_boosted_survival_conditions_on_interval(self):
        hazard = BoostedTrees(feature_count=2, initial_logit=0, trees=(((1, 24.0, 1, 2), 0.0, -2.0),))
        model = BoostedSurvival(hazard=hazard)
        hours, risk = model.predict((3.0,))
        self.assertAlmostEqual(risk, 1 - 0.5 ** 4)
        self.assertGreater(hours, 0)
        self.assertLess(hours, HOURS[-1])
        restored = BoostedSurvival.model_validate_json(model.model_dump_json())
        self.assertEqual((hours, risk), restored.predict((3.0,)))

    def test_overlapping_targets_count_distinct_events_without_duplicating_points(self):
        time = datetime(2026, 11, 1, tzinfo=timezone.utc)
        events = (Failure("E1", "M01", time + timedelta(hours=6), None),
                  Failure("E2", "M01", time + timedelta(hours=24), None))
        result = summarize([("M01", time)], [events], [0.7])
        self.assertEqual(result["tp"], 1)
        self.assertEqual(result["failures"], 2)
        self.assertEqual(result["lead_hours"], {"E1": 6, "E2": 24})
