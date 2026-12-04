"""Проверки метрик, состава выборки и границы между сбоем и отказом от ответа."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from cnc_team import evaluate_rules as bench
from cnc_team.agents import _question_models as models
from cnc_team.contracts import Rule, RuleQuestionAnswer, SourceRef


ROOT = Path(__file__).resolve().parents[1]
QUESTIONS = ROOT / "examples/rule-questions/questions.json"
EXAMPLE_RUN = ROOT / "examples/np04-route"


def clause(key):
    return Rule(rule_id=key, quote=f"Оригинальный текст {key}.", applies_to="Пример.",
                source=SourceRef(file_id="A04", locator=key))


def cases():
    rows = [{"id": f"Q{i}", "question": f"Учебный вопрос {i}?", "expected_ids": ["R1"]} for i in range(20)]
    rows[0]["expected_ids"] = []
    rows[1]["expected_ids"] = ["R1", "R2"]
    return rows


class EvaluationTests(unittest.TestCase):
    def setUp(self):
        self.corpus = (clause("R1"), clause("R2"))
        self.cases = bench.read_questions(json.dumps(cases()).encode(), {"R1", "R2"})

    def test_metrics_account_for_partial_answers_false_positive_and_failed_request(self):
        def reply(method, question, candidates):
            self.assertIs(candidates, self.corpus)
            self.assertIsInstance(question, str)
            index = int(question.split()[2][:-1])
            common = dict(method=method, question=question, model_id=models.ALICE_MODEL)
            if index == 2:
                return RuleQuestionAnswer(**common, status="invalid_response", note="Модель вернула неизвестный номер")
            return RuleQuestionAnswer(**common, status="answered", matches=(self.corpus[0],))
        with patch.object(models, "check_config"), patch.object(bench.rule_questions, "answer_question", side_effect=reply) as select:
            result = bench.run_method("alice", self.cases, self.corpus)
        self.assertEqual(select.call_count, 20)
        self.assertEqual(result["status_counts"], {"answered": 19, "invalid_response": 1})
        self.assertEqual(result["coverage"], 19 / 20)
        scores = result["metrics"]
        self.assertEqual((scores["tp"], scores["fp"], scores["fn"]), (18, 1, 1))
        self.assertEqual(scores["exact_rate_on_all"], 17 / 20)
        self.assertEqual(scores["micro_recall"], 18 / 19)
        self.assertEqual(scores["false_answers_on_no_answer_cases"], 1)
        self.assertIsNone(result["questions"][2]["predicted_ids"])

    def test_no_answer_is_distinct_from_unavailable(self):
        from_provider = RuleQuestionAnswer(question=self.cases[0].question, method="search", model_id="test",
                                          status="no_answer")
        with patch.object(bench.rule_questions, "answer_question", return_value=from_provider):
            answered = bench.run_method("search", self.cases[:1], self.corpus)
        self.assertEqual(answered["metrics"]["exact_matches"], 1)
        self.assertEqual(answered["questions"][0]["predicted_ids"], [])
        with patch.object(models, "check_config", side_effect=models.Unconfigured("Нет подключения")), \
                patch.object(bench.rule_questions, "answer_question") as selector:
            missing = bench.run_method("alice", self.cases, self.corpus)
        selector.assert_not_called()
        self.assertIsNone(missing["metrics"])
        self.assertEqual(missing["status_counts"], {"not_configured": 20})

    def test_wrong_quote_cannot_earn_credit(self):
        forged = self.corpus[0].model_copy(update={"quote": "Свободный пересказ"})
        response = RuleQuestionAnswer(method="search", question=self.cases[2].question, model_id="test",
                                      status="answered", matches=(forged,))
        with patch.object(bench.rule_questions, "answer_question", return_value=response):
            report = bench.run_method("search", self.cases[2:3], self.corpus)
        self.assertEqual(report["status_counts"], {"invalid_response": 1})
        self.assertIsNone(report["metrics"])

    def test_reject_duplicate_question_unavailable_gold_and_wrong_count(self):
        for rows in (cases()[:19], [*cases()[:-1], cases()[4]]):
            with self.assertRaises(ValueError):
                bench.read_questions(json.dumps(rows).encode(), {"R1", "R2"})
        with self.assertRaisesRegex(ValueError, "Q1"):
            bench.read_questions(json.dumps(cases()).encode(), {"R1"})

    def test_cli_default_is_offline_and_does_not_overwrite(self):
        with TemporaryDirectory() as tmp:
            data = Path(tmp)
            test_file = data / "questions.json"
            test_file.write_text(json.dumps(cases()), encoding="utf-8")
            output = data / "results/report.json"
            args = ["--run", str(data), "--data", str(data), "--questions", str(test_file), "--out", str(output)]
            with patch.object(bench, "load_corpus", return_value=(self.corpus, {"file_id": "A04"})), \
                    patch.object(models, "select_model_ids", side_effect=AssertionError("Облачная модель вызвана")), \
                    redirect_stdout(StringIO()):
                self.assertEqual(bench.main(args), 0)
            raw = output.read_bytes()
            result = json.loads(raw)
            self.assertEqual(set(result["methods"]), {"search"})
            self.assertEqual(result["methods"]["search"]["completed"], 20)
            self.assertEqual(len(result["questions_sha256"]), 64)
            with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                bench.main(args)
            self.assertEqual(raw, output.read_bytes())

    @unittest.skipUnless(os.environ.get("CNC_TEAM_DATA") and Path(os.environ["CNC_TEAM_DATA"]).is_dir(),
                         "Нужен распакованный комплект NP-04.")
    def test_registered_word_and_gold_form_the_same_corpus_as_agent_1(self):
        with patch.object(models, "select_model_ids", side_effect=AssertionError("Неожиданный вызов модели")):
            report = bench.evaluate(EXAMPLE_RUN, Path(os.environ["CNC_TEAM_DATA"]), QUESTIONS, ["search"])
        self.assertEqual(report["corpus"]["file_id"], "A04")
        ids = report["corpus"]["candidate_ids"]
        self.assertEqual(len(ids), 17)
        self.assertIn("N05", ids)
        self.assertEqual(len(report["corpus"]["source_sha256"]), 64)
        self.assertEqual(report["methods"]["search"]["completed"], 20)
        self.assertEqual(len(report["methods"]["search"]["questions"]), 20)
