from io import BytesIO
import unittest
from unittest.mock import patch

from docx import Document
from cnc_team.agents import document_questions as agent


class DocumentQuestionsTest(unittest.TestCase):
    def setUp(self):
        doc = Document()
        doc.add_heading("Контроль", 1)
        row = doc.add_table(rows=1, cols=2).rows[0]
        row.cells[0].text = "Давление"
        row.cells[1].text = "Контрольное давление  5 бар."
        buf = BytesIO()
        doc.save(buf)
        self.items = agent.passages("A07_01", buf.getvalue())

    def test_citation_comes_from_cell(self):
        def reply(instruction, payload, schema, fields):
            if schema == "verification":
                return {"verdict": "подтверждено"}
            cell = next(c for c in payload["excerpts"] if "бар" in c["quote"])
            return {"decision": "цитата", "ids": str(cell["id"])}
        with patch.object(agent.models, "_local_chat", side_effect=reply):
            actual = agent.answer("Какое контрольное давление в бар?", self.items)
        self.assertEqual(actual["evidence"], [
            {"ref": "A07_01/T1R1", "column": 2, "quote": "Контрольное давление  5 бар."}])

    def test_unsupported_negative_and_unknown_source(self):
        with patch.object(agent.models, "_local_chat", return_value={"verdict": "не установлено"}):
            actual = agent.answer("Нужно ли согласовать давление?", self.items)
        self.assertEqual({"decision": "нет сведений", "evidence": []}, actual)
        with patch.object(agent.models, "_local_chat", return_value={"decision": "да", "ids": "999999"}):
            with self.assertRaises(agent.models.InvalidResponse):
                agent.answer("Какое давление?", self.items)
