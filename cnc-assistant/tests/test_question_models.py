"""Ответы Alice проверяются на вымышленных пунктах, без вызова внешних API."""
import json
import os
import unittest
from unittest.mock import Mock, patch

from cnc_team.agents import _question_models as client
from cnc_team.contracts import Rule, SourceRef


class QuestionModelTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"YANDEX_API_KEY": "test-key", "YANDEX_FOLDER_ID": "test-folder"}))
        self.cloud = self.enterContext(patch.object(client, "HTTPSConnection"))
        self.response = Mock(status=200)
        self.cloud.return_value.getresponse.return_value = self.response
        self.question = "Когда подписать карточку?"
        self.rules = (Rule(rule_id="T01", quote="Подпишите карточку после сверки.",
                           applies_to="Проверка", source=SourceRef(file_id="DEMO", locator="Проверка, 1")),)
        self.uri = "gpt://test-folder/aliceai-llm-flash"

    def answer(self, name, content='{"rule_ids":["T01"]}', finish="stop"):
        self.response.read.return_value = json.dumps({
            "model": name, "choices": [{"message": {"content": content}, "finish_reason": finish}],
        }).encode()

    def choose(self):
        return client.select_model_ids(self.question, self.rules)

    def test_alice_receives_only_question_and_clauses_through_https(self):
        self.answer(self.uri)
        self.assertEqual(self.choose(), ("T01",))
        self.cloud.assert_called_once_with("ai.api.cloud.yandex.net", timeout=client._TIMEOUT)
        method, path, body, headers = self.cloud.return_value.request.call_args.args
        cloud_request = json.loads(body)
        self.assertEqual(("POST", "/v1/chat/completions"), (method, path))
        self.assertEqual(self.uri, cloud_request["model"])
        self.assertEqual({"role": "system", "content": client._INSTRUCTION}, cloud_request["messages"][0])
        fmt = cloud_request["response_format"]
        self.assertEqual("json_schema", fmt["type"])
        self.assertEqual(["rule_ids"], fmt["json_schema"]["schema"]["required"])
        self.assertEqual("Api-Key test-key", headers["Authorization"])
        self.assertEqual("test-folder", headers["OpenAI-Project"])
        self.assertEqual("false", headers["x-data-logging-enabled"])
        self.assertEqual({"question": self.question, "clauses": [{"id": "T01", "text": self.rules[0].quote}]},
                         json.loads(cloud_request["messages"][1]["content"]))
        self.cloud.return_value.close.assert_called_once()

    def test_exact_alice_name_or_own_uri_can_abstain(self):
        for name in (self.uri, client.ALICE_MODEL):
            with self.subTest(name=name):
                self.answer(name, '{"rule_ids":[]}')
                self.assertEqual((), self.choose())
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
        self.response.read.return_value = b"!" * (client._MAX_BYTES + 1)
        with self.assertRaises(client.InvalidResponse):
            self.choose()
        self.response.read.assert_called_with(client._MAX_BYTES + 1)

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
        self.assertEqual(2, self.cloud.return_value.close.call_count)

    def test_invalid_settings_do_not_make_requests(self):
        client.check_config()
        for env in ({"YANDEX_FOLDER_ID": ""}, {"YANDEX_API_KEY": ""}, {"YANDEX_FOLDER_ID": "bad\r\nfolder"}):
            with self.subTest(env=list(env)), patch.dict(os.environ, env):
                with self.assertRaises(client.Unconfigured):
                    client.check_config()
                with self.assertRaises(client.Unconfigured):
                    self.choose()
        self.cloud.assert_not_called()


if __name__ == "__main__":
    unittest.main()
