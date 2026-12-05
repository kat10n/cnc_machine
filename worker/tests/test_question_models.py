"""Ответы Alice проверяются на вымышленных пунктах, без вызова внешних API."""
import json
import os
import unittest
from unittest.mock import Mock, patch

from cnc_team.agents import _question_models as client
from cnc_team.agents.rule_questions import answer_question
from cnc_team.contracts import Rule, SourceRef


class QuestionModelTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"CNC_ALLOW_CLOUD": "1", "YANDEX_API_KEY": "test-key",
                                                  "YANDEX_FOLDER_ID": "test-folder"}))
        self.cloud = self.enterContext(patch.object(client, "HTTPSConnection"))
        self.response = Mock(status=200)
        self.cloud.return_value.getresponse.return_value = self.response
        self.question = "Когда подписать карточку?"
        self.rules = (Rule(rule_id="T01", quote="Подпишите карточку после сверки.",
                           applies_to="Проверка", source=SourceRef(file_id="DEMO", locator="Проверка, 1")),)
        self.uri = "gpt://test-folder/aliceai-llm-flash"

    def answer(self, name, content='{"rule_ids":["T01"]}', finish="stop",
               verification=None):
        if verification is None:
            verification = {"answer": "После сверки.", "refs": [1]}
        payloads = (content, json.dumps(verification, ensure_ascii=False))
        self.mock_replies(name, zip(payloads, (finish, "stop")))

    def mock_replies(self, name, replies):
        self.response.read.side_effect = [
            json.dumps({"model": name, "choices": [
                {"message": {"content": payload}, "finish_reason": reason}
            ]}).encode() for payload, reason in replies
        ]

    def choose(self):
        return client.select_model_ids(self.question, self.rules)

    def test_alice_receives_question_and_only_public_sources_at_each_stage(self):
        self.answer(self.uri)
        self.assertEqual(self.choose(), ("T01",))
        self.assertEqual(2, self.cloud.return_value.request.call_count)
        for request in self.cloud.call_args_list:
            self.assertEqual(("ai.api.cloud.yandex.net",), request.args)
            self.assertEqual(client._TIMEOUT, request.kwargs["timeout"])
        payloads = []
        for request in self.cloud.return_value.request.call_args_list:
            method, path, body, headers = request.args
            self.assertEqual(("POST", "/v1/chat/completions"), (method, path))
            self.assertEqual("Api-Key test-key", headers["Authorization"])
            self.assertEqual("test-folder", headers["OpenAI-Project"])
            self.assertEqual("false", headers["x-data-logging-enabled"])
            cloud_request = json.loads(body)
            self.assertEqual(self.uri, cloud_request["model"])
            self.assertEqual("json_schema", cloud_request["response_format"]["type"])
            payloads.append(cloud_request)
        first, second = payloads
        self.assertEqual({"role": "system", "content": client._INSTRUCTION}, first["messages"][0])
        self.assertEqual(["rule_ids"], first["response_format"]["json_schema"]["schema"]["required"])
        self.assertEqual({"question": self.question, "clauses": [{"id": "T01", "text": self.rules[0].quote}]},
                         json.loads(first["messages"][1]["content"]))
        self.assertEqual({"question": self.question, "excerpts": [{"ref": 1, "text": self.rules[0].quote}]},
                         json.loads(second["messages"][1]["content"]))
        self.assertEqual({"answer", "refs"}, set(second["response_format"]["json_schema"]["schema"]["required"]))
        self.assertNotIn("T01", second["messages"][1]["content"])
        self.assertGreaterEqual(self.cloud.return_value.close.call_count, 1)

    def test_exact_alice_name_or_own_uri_can_abstain(self):
        for name in (self.uri, client.ALICE_MODEL):
            with self.subTest(name=name):
                self.cloud.return_value.request.reset_mock()
                self.answer(name, '{"rule_ids":[]}')
                self.assertEqual((), self.choose())
                self.cloud.return_value.request.assert_called_once()
        for name in ("gpt://other/aliceai-llm-flash", self.uri + "-other", "aliceai-llm",
                     self.uri + "?redirect=other"):
            with self.subTest(name=name), self.assertRaises(client.InvalidResponse):
                self.answer(name)
                self.choose()

    def test_served_flash_revision_returns_the_selected_clause(self):
        self.answer("gpt://aliceai-llm-flash/latest")
        self.assertEqual(("T01",), self.choose())
        for name in ("gpt://aliceai-llm/latest", "gpt://other/aliceai-llm-flash/latest"):
            with self.subTest(name=name), self.assertRaises(client.InvalidResponse):
                self.answer(name)
                self.choose()

    def test_no_quote_even_when_valid_id_duplicate_unknown_and_wrong_types(self):
        for content in ('{"rule_ids":["T01"],"quote":"Подпишите карточку после сверки."}',
                        '{"rule_ids":["T01","S99"]}', '{"rule_ids":["T01","T01"]}', '{"rule_ids":[1]}',
                        '{"rule_ids":null}', '{"rule_ids":"T01"}', '{}', '["T01"]', 'текст {"rule_ids":["T01"]}',
                        '{"rule_ids":["S99"],"rule_ids":["T01"]}'):
            with self.subTest(content=content), self.assertRaises(client.InvalidResponse):
                self.answer(self.uri, content)
                self.choose()
        self.answer(self.uri, finish="length")
        with self.assertRaises(client.InvalidResponse):
            self.choose()
        self.response.read.side_effect = None
        self.response.read.return_value = b"!" * (client._MAX_BYTES + 1)
        with self.assertRaises(client.InvalidResponse):
            self.choose()
        self.response.read.assert_called_with(client._MAX_BYTES + 1)

    def test_reference_to_external_register_does_not_supply_a_numeric_answer(self):
        question = "Сколько литров вмещает ёмкость Ф?"
        rule = self.rules[0].model_copy(update={"quote": "Вместимость каждой ёмкости указывается в паспорте."})
        self.answer(self.uri, verification={"answer": "", "refs": []})
        result = answer_question("alice", question, (rule,))
        self.assertEqual("no_answer", result.status)
        self.assertFalse(result.matches)
        self.assertIn("A04", result.note)
        self.assertEqual(2, self.cloud.return_value.request.call_count)

    def test_confirmed_value_returns_original_quote_without_generated_answer(self):
        question = "Какова вместимость ёмкости Г в литрах?"
        rule = self.rules[0].model_copy(update={"quote": "Ёмкость Г вмещает 40 л."})
        generated = "По правилам вместимость ёмкости Г составляет 40 л."
        self.answer(self.uri, verification={"answer": generated, "refs": [1]})
        result = answer_question("alice", question, (rule,))
        self.assertEqual("answered", result.status)
        self.assertEqual((rule,), result.matches)
        self.assertNotIn(generated, result.model_dump_json())

    def test_second_stage_can_remove_a_thematically_related_clause(self):
        extra = self.rules[0].model_copy(update={"rule_id": "T02", "quote": "Храните карточку в архиве."})
        self.answer(self.uri, '{"rule_ids":["T01","T02"]}',
                    verification={"answer": "В архиве.", "refs": [2]})
        result = answer_question("alice", "Где хранить карточку?", self.rules + (extra,))
        self.assertEqual((extra,), result.matches)

    def compound_answer(self, parts, selected=("T01",), expanded=None):
        replies = [{"rule_ids": list(selected)}, {"parts": parts}]
        if expanded is not None:
            replies.append({"parts": expanded})
        self.mock_replies(self.uri, ((json.dumps(reply, ensure_ascii=False), "stop") for reply in replies))

    def test_two_questions_are_answered_with_support_for_each_part(self):
        extra = self.rules[0].model_copy(update={"rule_id": "T02", "quote": "Копию оставляют в архиве."})
        first = self.rules[0].model_copy(update={"quote": "Акт оформляют в двух экземплярах."})
        parts = [{"part": 1, "answer": "Оформите два экземпляра.", "refs": [1]},
                 {"part": 2, "answer": "Оставьте в архиве.", "refs": [2]}]
        self.compound_answer(parts, selected=("T01", "T02"))
        question = "Как оформлять акт? А где оставить копию?"
        unrelated = self.rules[0].model_copy(update={"rule_id": "T03", "quote": "Шкаф закрывают ключом."})
        result = answer_question("alice", question, (first, extra, unrelated))
        self.assertEqual("answered", result.status)
        self.assertEqual({first.rule_id, extra.rule_id}, {r.rule_id for r in result.matches})
        self.assertNotIn(parts[0]["answer"], result.model_dump_json())
        self.assertEqual(["clause_selection", "compound_evidence"], self.requested_stages())
        request = self.cloud.return_value.request.call_args.args
        message = json.loads(request[2])["messages"][1]["content"]
        data = json.loads(message)
        self.assertEqual({"question", "parts", "excerpts"}, set(data))
        self.assertEqual(question, data["question"])
        self.assertEqual(2, len(data["parts"]))
        self.assertIn("оформлять акт", data["parts"][0].casefold())
        self.assertIn("где оставить копию", data["parts"][1].casefold())
        self.assertEqual([{"ref": 1, "text": first.quote}, {"ref": 2, "text": extra.quote}], data["excerpts"])

    def test_unanswered_half_makes_the_whole_compound_answer_incomplete(self):
        question = "Где указан номер и какова цена?"
        rule = self.rules[0].model_copy(update={"quote": "Номер указан в акте."})
        self.compound_answer([{"part": 1, "answer": "В акте.", "refs": [1]},
                              {"part": 2, "answer": "", "refs": []}])
        result = answer_question("alice", question, (rule,))
        self.assertEqual("no_answer", result.status)
        self.assertFalse(result.matches)
        self.assertEqual(["clause_selection", "compound_evidence"], self.requested_stages())

    def test_different_parts_can_use_the_same_source_clause(self):
        question = "Где указан номер, а какой цвет у бланка?"
        rule = self.rules[0].model_copy(update={"quote": "Номер указан на зелёном бланке."})
        self.compound_answer([{"part": 1, "answer": "На бланке.", "refs": [1]},
                              {"part": 2, "answer": "Зелёный.", "refs": [1]}])
        result = answer_question("alice", question, (rule,))
        self.assertEqual("answered", result.status)
        self.assertEqual((rule,), result.matches)
        self.assertEqual(["clause_selection", "compound_evidence"], self.requested_stages())

    def test_invalid_evidence_for_any_part_is_a_protocol_error(self):
        question = "Когда подписать карточку и где её хранить?"
        empty = {"part": 1, "answer": "", "refs": []}
        supported = {"part": 2, "answer": "В архиве.", "refs": [1]}
        for evidence in ([empty], [empty, empty], [empty, dict(supported, part=3)],
                         [dict(empty, part=True), supported], [empty, dict(supported, refs=[0])],
                         [empty, dict(supported, refs=[2])], [empty, dict(supported, refs=[1, 1])],
                         [empty, dict(supported, refs=[True])], [empty, dict(supported, refs=[])],
                         [empty, dict(supported, answer="")]):
            with self.subTest(evidence=evidence):
                self.cloud.return_value.request.reset_mock()
                self.compound_answer(evidence)
                extra = self.rules[0].model_copy(update={"rule_id": "T02", "quote": "Храните карточку в архиве."})
                result = answer_question("alice", question, self.rules + (extra,))
                self.assertEqual("invalid_response", result.status)
                self.assertFalse(result.matches)
                self.assertEqual(["clause_selection", "compound_evidence"], self.requested_stages())

    def test_full_corpus_supplies_a_part_missing_from_the_selection(self):
        question = "Когда подписать карточку и где её хранить?"
        extra = self.rules[0].model_copy(update={"rule_id": "T02", "quote": "Храните карточку в архиве."})
        partial = [{"part": 1, "answer": "После сверки.", "refs": [1]},
                   {"part": 2, "answer": "", "refs": []}]
        complete = [partial[0], {"part": 2, "answer": "В архиве.", "refs": [2]}]
        for timeout in (False, True):
            with self.subTest(timeout_during_full_review=timeout):
                conn = self.cloud.return_value
                conn.request.reset_mock()
                attempts = ["clause_selection", "compound_evidence", "compound_evidence"]
                conn.request.side_effect = None
                if timeout:
                    conn.request.side_effect = [None, None, TimeoutError(), None]
                    attempts.append("compound_evidence")
                self.compound_answer(partial, selected=("T01",), expanded=complete)
                result = answer_question("alice", question, self.rules + (extra,))
                self.assertEqual("answered", result.status)
                self.assertEqual({r.rule_id for r in result.matches}, {"T01", "T02"})
                self.assertEqual(attempts, self.requested_stages())
                # If the full-corpus call times out, retry that payload, without repeating the subset review.
                for i, call in enumerate(conn.request.call_args_list[1:]):
                    body = json.loads(call.args[2])
                    data = json.loads(body["messages"][1]["content"])
                    texts = [e["text"] for e in data["excerpts"]]
                    self.assertEqual([self.rules[0].quote] if i == 0 else [self.rules[0].quote, extra.quote], texts)

    def test_compound_empty_selection_goes_directly_to_all_sources(self):
        question = "Где указан номер, а какой цвет у бланка?"
        rule = self.rules[0].model_copy(update={"quote": "Номер указан на зелёном бланке."})
        self.compound_answer([{"part": 1, "answer": "На бланке.", "refs": [1]},
                              {"part": 2, "answer": "Зелёный.", "refs": [1]}], selected=())
        result = answer_question("alice", question, (rule,))
        self.assertEqual((rule,), result.matches)
        self.assertEqual(["clause_selection", "compound_evidence"], self.requested_stages())

    def test_joined_nouns_in_a_single_question_keep_the_two_stage_path(self):
        question = "Как выбрать оснастку и режим?"
        rule = self.rules[0].model_copy(update={"quote": "Выбирайте оснастку и режим по каталогу."})
        self.answer(self.uri, verification={"answer": "По каталогу.", "refs": [1]})
        result = answer_question("alice", question, (rule,))
        self.assertEqual((rule,), result.matches)
        self.assertEqual(["clause_selection", "evidence_review"], self.requested_stages())

    def test_invalid_verification_is_not_a_contextual_abstention(self):
        for evidence in ({"answer": "После сверки.", "refs": [2]},
                         {"answer": "После сверки.", "refs": [0]},
                         {"answer": "После сверки.", "refs": [True]},
                         {"answer": "После сверки.", "refs": ["1"]},
                         {"answer": "После сверки.", "refs": [1, 1]},
                         {"answer": "", "refs": [1]},
                         {"answer": "После сверки.", "refs": []}):
            with self.subTest(evidence=evidence):
                self.answer(self.uri, verification=evidence)
                result = answer_question("alice", self.question, self.rules)
                self.assertEqual("invalid_response", result.status)
                self.assertFalse(result.matches)

    def test_verification_network_error_does_not_release_unverified_candidates(self):
        self.answer(self.uri)
        self.cloud.return_value.request.side_effect = [None, TimeoutError("private details"), TimeoutError()]
        result = answer_question("alice", self.question, self.rules)
        self.assertEqual("unavailable", result.status)
        self.assertFalse(result.matches)
        self.assertNotIn("private details", result.note)

    def test_network_failure_never_exposes_key_or_server_body(self):
        self.response.status = 401
        self.response.read.return_value = b"test-key and private text"
        with self.assertRaisesRegex(client.SelectionError, "401") as ctx:
            self.choose()
        self.assertNotIn("test-key", str(ctx.exception))
        self.response.read.assert_not_called()
        self.cloud.return_value.request.side_effect = TimeoutError("test-key")
        with self.assertRaises(client.SelectionError) as ctx:
            self.choose()
        self.assertNotIsInstance(ctx.exception, client.InvalidResponse)
        self.assertNotIn("test-key", str(ctx.exception))
        self.assertEqual(3, self.cloud.return_value.close.call_count)

    def requested_stages(self):
        return [json.loads(request.args[2])["response_format"]["json_schema"]["name"]
                for request in self.cloud.return_value.request.call_args_list]

    def test_selection_timeout_recovers_without_repeating_review(self):
        self.answer(self.uri)
        self.cloud.return_value.request.side_effect = [TimeoutError(), None, None]
        self.assertEqual(("T01",), self.choose())
        self.assertEqual(["clause_selection", "clause_selection", "evidence_review"], self.requested_stages())

    def test_review_connection_reset_recovers_without_rerunning_selection(self):
        self.answer(self.uri)
        self.cloud.return_value.request.side_effect = [None, ConnectionResetError(), None]
        self.assertEqual(("T01",), self.choose())
        self.assertEqual(["clause_selection", "evidence_review", "evidence_review"], self.requested_stages())

    def test_only_one_retry_is_available_for_both_stages_together(self):
        self.answer(self.uri)
        self.cloud.return_value.request.side_effect = [TimeoutError(), None, ConnectionResetError()]
        result = answer_question("alice", self.question, self.rules)
        self.assertEqual("unavailable", result.status)
        self.assertIn("повтор", result.note.casefold())
        self.assertFalse(result.matches)
        self.assertEqual(["clause_selection", "clause_selection", "evidence_review"], self.requested_stages())

    def test_retry_transient_http_status_but_not_other_status_or_unknown_io_error(self):
        conn = self.cloud.return_value
        for code in (502, 503, 504):
            with self.subTest(code=code):
                conn.request.reset_mock()
                self.answer(self.uri, '{"rule_ids":[]}')
                conn.getresponse.side_effect = [Mock(status=code), self.response]
                self.assertEqual((), self.choose())
                self.assertEqual(["clause_selection", "clause_selection"], self.requested_stages())
        for code in (400, 401, 429, 500):
            with self.subTest(code=code):
                conn.request.reset_mock()
                conn.getresponse.side_effect = [Mock(status=code)]
                with self.assertRaisesRegex(client.SelectionError, str(code)):
                    self.choose()
                conn.request.assert_called_once()
        conn.request.reset_mock()
        conn.request.side_effect = OSError("private")
        with self.assertRaises(client.SelectionError):
            self.choose()
        conn.request.assert_called_once()

    def test_final_question_mark_is_optional_for_a_second_question(self):
        parts = client._question_parts("Где записан номер? А когда срок")
        self.assertEqual(["Где записан номер", "А когда срок"], parts)
        self.assertEqual(["Где записан номер"], client._question_parts("Где записан номер? Для отчёта нужен код."))

    def test_invalid_settings_do_not_make_requests(self):
        client.check_config()
        for env in ({"YANDEX_FOLDER_ID": ""}, {"YANDEX_API_KEY": ""}, {"YANDEX_FOLDER_ID": "bad\r\nfolder"}):
            with self.subTest(env=list(env)), patch.dict(os.environ, env):
                with self.assertRaises(client.Unconfigured):
                    client.check_config()
                with self.assertRaises(client.Unconfigured):
                    self.choose()
        self.cloud.assert_not_called()

    def test_cloud_disabled_even_with_valid_credentials(self):
        with patch.dict(os.environ, {"CNC_ALLOW_CLOUD": "0"}):
            result = answer_question("alice", self.question, self.rules)
        self.assertEqual("unavailable", result.status)
        self.cloud.assert_not_called()

    def test_local_model_only_receives_excerpts_over_loopback(self):
        name = "giga-test"
        with patch.dict(os.environ, {"CNC_LOCAL_MODEL": name}), patch.object(client, "HTTPConnection") as local:
            conn = local.return_value
            conn.getresponse.return_value = self.response
            for ref, status in [(1, "answered"), (99, "invalid_response")]:
                self.mock_replies(name, [(json.dumps({"refs": [ref], "answer": "После сверки."}), "stop")])
                result = answer_question("local", self.question, self.rules)
                self.assertEqual(status, result.status)
                self.assertEqual(name, result.model_id)
                if status == "answered":
                    self.assertEqual(self.rules, result.matches)
            local.assert_called_with("127.0.0.1", 8081, timeout=120)
            _, _, body, headers = conn.request.call_args.args
            self.assertNotIn("Authorization", headers)
            payload = json.loads(json.loads(body)["messages"][1]["content"])
            self.assertEqual(payload["excerpts"], [{"ref": 1, "text": self.rules[0].quote}])
            conn.request.side_effect = ConnectionRefusedError()
            self.assertEqual("unavailable", answer_question("local", self.question, self.rules).status)
        self.cloud.assert_not_called()


if __name__ == "__main__":
    unittest.main()
