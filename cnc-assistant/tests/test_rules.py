"""Проверка цитат в исходном DOCX и фактической передачи 1 → 3."""
from contextlib import redirect_stderr, redirect_stdout
from importlib.util import find_spec
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4
from zipfile import ZipFile

from docx import Document

from cnc_team import agents
from cnc_team.__main__ import main, read_run
from cnc_team.contracts import RouteInput, RouteOutput, RulesOutput
from cnc_team.intake import build_manifest
from cnc_team.runtime import RunFiles, initial_requests


EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "np04-route"


def cli(*args):
    stdout, stderr = StringIO(), StringIO()
    with redirect_stdout(stdout), redirect_stderr(stderr):
        result = main([str(arg) for arg in args])
    return result or 0, stderr.getvalue()


def doc_bytes(doc):
    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()


def demo_forms():
    doc = Document()
    doc.add_heading("Как заполнять карты", 1)
    table = doc.add_table(rows=0, cols=2)
    for tag, text in (
        ("Документ", "Что внести в форму"),
        ("Маршрутная карта (МК)", "Перечислить рабочие места."),
        ("Операционная карта (ОК)", "Перечислить действия."),
        ("ОК технического контроля", "Записать критерий измерения."),
        ("Карта эскизов (КЭ)", "Связать эскиз с рабочим местом."),
    ):
        cells = table.add_row().cells
        cells[0].text, cells[1].text = tag, text
    doc.add_heading("Пример заполнения МК", 1)
    doc.add_paragraph("Переписать вымышленное назначение из демонстрации.")
    return doc


class SourceDocumentTests(unittest.TestCase):
    def test_numbered_paragraph_and_form_instruction_retain_verbatim_evidence(self):
        from cnc_team.agents._rule_sources import read_sections

        doc = Document()
        doc.add_heading("Учёт режима", 1)
        p = doc.add_paragraph("U31. Перед обработкой ")
        p.add_run("сверьте показание").bold = True
        p.add_run(" датчика.")
        sections, _ = read_sections(doc_bytes(doc), doc_bytes(demo_forms()))
        rows = {row.rule_id: row for row in sections}
        self.assertEqual("Перед обработкой сверьте показание датчика.", rows["U31"].text)
        self.assertEqual(("A04", "U31"), (rows["U31"].source.file_id, rows["U31"].source.locator))
        self.assertEqual("Перечислить рабочие места.", rows["FORM-MK"].text)
        self.assertIn("Маршрутная карта", rows["FORM-MK"].source.locator)
        self.assertFalse(any("вымышленное назначение" in row.text for row in sections))

    def test_duplicate_rule_ids_do_not_silently_overwrite_first_source(self):
        from cnc_team.agents._rule_sources import read_sections

        doc = Document()
        doc.add_heading("Условия цеха", 1)
        doc.add_paragraph("U31. Направлять на контроль до смены.")
        doc.add_paragraph("U31. Направлять на контроль после смены.")
        with self.assertRaisesRegex(ValueError, "U31"):
            read_sections(doc_bytes(doc), doc_bytes(demo_forms()))


@unittest.skipUnless(os.environ.get("CNC_TEAM_DATA"), "Задайте CNC_TEAM_DATA с комплектом команды 4.")
class ParticipantRulesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.context, cls.manifest = read_run(EXAMPLE)
        cls.data = Path(os.environ["CNC_TEAM_DATA"]).expanduser().resolve()
        if cls.data.is_file():
            tmp = TemporaryDirectory()
            cls.addClassCleanup(tmp.cleanup)
            with ZipFile(cls.data) as archive:
                cls.data = Path(tmp.name)
                for entry in cls.manifest.files.values():
                    target = cls.data / entry.path
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(archive.read(entry.path))

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def new_revision(self, transform, *, target="U03."):
        data = self.root / "changed"
        copytree(self.data, data)
        path = data / self.manifest.files["A04"].path
        doc = Document(path)
        paragraph = next(p for p in doc.paragraphs if p.text.startswith(target))
        original = paragraph.text
        transform(paragraph)
        doc.save(path)
        manifest = build_manifest(data, part_id=self.context.part_id)
        context = self.context.model_copy(update={"run_id": uuid4(), "dataset_version": manifest.dataset_version})
        roles = agents.bind(RunFiles(data, manifest, self.root))
        return original, context, roles, roles.rules(initial_requests(context, manifest)[0])

    def route_with_rules(self, context, roles, rules):
        packet = json.loads((EXAMPLE / "03-route-in.json").read_bytes())
        for message in (packet, packet["geometry"], packet["forecast"]):
            message["context"] = context.model_dump(mode="json")
        packet["rules"] = rules.model_dump(mode="json")
        return roles.route(RouteInput.model_validate(packet))

    def test_cli_rules_exposes_detailed_source_for_every_returned_quote(self):
        request, _, _ = initial_requests(self.context, self.manifest)
        request_path = self.root / "rules-in.json"
        request_path.write_text(request.model_dump_json(), encoding="utf-8")
        out = self.root / "rules"
        code, err = cli("agent", "rules", "--run", EXAMPLE, "--data", self.data,
                        "--request", request_path, "--out", out)
        self.assertEqual(0, code, err)
        result = RulesOutput.model_validate_json((out / "response.json").read_bytes())
        self.assertEqual(request.context, result.context)
        self.assertFalse(result.requires_engineering_review)
        self.assertIsNone(result.question_answer)
        legacy = {**result.model_dump(), "model_assistance": None}
        self.assertEqual(result, RulesOutput.model_validate(legacy))
        self.assertNotIn("model_assistance", result.model_dump())
        self.assertFalse(result.questions)
        self.assertNotIn("N05", {r.rule_id for r in result.rules})
        self.assertNotIn("FORM-KE", {r.rule_id for r in result.rules})
        source_doc = Document(self.data / self.manifest.files["A04"].path)
        paragraphs = {par.text.partition(". ")[0]: par.text for par in source_doc.paragraphs}
        forms_doc = Document(self.data / self.manifest.files["A07_01"].path)
        instructional_cells = {row.cells[1].text: row.cells[0].text for row in forms_doc.tables[0].rows[1:]}
        self.assertTrue({"N06", "U03", "U04"} <= {r.rule_id for r in result.rules})
        self.assertTrue(any(r.source.file_id == "A07_01" for r in result.rules))
        for rule in result.rules:
            with self.subTest(rule=rule.rule_id):
                if rule.source.file_id == "A04":
                    self.assertEqual(rule.rule_id, rule.source.locator)
                    self.assertEqual(paragraphs[rule.rule_id].partition(". ")[2], rule.quote)
                else:
                    self.assertEqual("A07_01", rule.source.file_id)
                    self.assertIn(rule.quote, instructional_cells)
                    self.assertIn(instructional_cells[rule.quote], rule.source.locator)

    def test_sketch_release_adds_both_conditional_sources(self):
        req = initial_requests(self.context, self.manifest)[0]
        roles = agents.bind(RunFiles(self.data, self.manifest, self.root))
        mandatory = roles.rules(req)
        with_sketch = roles.rules(req.model_copy(update={"include_sketch": True}))
        baseline = {r.rule_id for r in mandatory.rules}
        extra = {r.rule_id for r in with_sketch.rules} - baseline
        self.assertEqual({"N05", "FORM-KE"}, extra)
        self.assertFalse(with_sketch.requires_engineering_review)

    @unittest.skipUnless(find_spec("OCP"), "Установите cnc-team[geometry] для проверки связки 1/2 → 3.")
    def test_real_rules_and_geometry_replace_snapshots_and_reach_the_route(self):
        packet = json.loads((EXAMPLE / "03-route-in.json").read_bytes())
        del packet["job"], packet["rules"], packet["geometry"]
        source = self.root / "forecast-and-context.json"
        source.write_text(json.dumps(packet, ensure_ascii=False), encoding="utf-8")
        out = self.root / "case"
        code, err = cli("route-export", "--read-rules", "--read-step", "--run", EXAMPLE,
                        "--data", self.data, "--request", source, "--out", out)
        self.assertEqual(0, code, err)
        trace = out / "trace"
        rules = RulesOutput.model_validate_json((trace / "rules-01-out.json").read_bytes())
        route_input = RouteInput.model_validate_json((trace / "route-01-in.json").read_bytes())
        self.assertEqual(rules, route_input.rules)
        self.assertEqual(initial_requests(self.context, self.manifest)[0].model_dump()["job"],
                         route_input.job.model_dump())
        route = RouteOutput.model_validate_json((trace / "route-01-out.json").read_bytes())
        self.assertEqual("proposed", route.status)
        refs = {r.rule_id: r.source for r in rules.rules}
        pocket = next(op for op in route.operations if op.operation_code == "OP30")
        control = next(op for op in route.operations if op.workstation_id == "Q01")
        self.assertIn(refs["U03"], pocket.sources)
        self.assertIn(refs["N06"], pocket.sources)
        self.assertIn(refs["U04"], control.sources)
        self.assertTrue((out / "route.docx").is_file())
        card = (out / "part.md").read_text(encoding="utf-8")
        self.assertIn("[A04 / U03](sources/A04.docx)", card)
        for key in ("A04", "A07_01"):
            self.assertEqual((self.data / self.manifest.files[key].path).read_bytes(),
                             (out / "sources" / f"{key}.docx").read_bytes())

    def test_question_returns_full_word_paragraph_even_for_optional_sketch(self):
        question = "Что указать на эскизе и как выбрать замену станку?"
        out = self.root / "answer"
        with patch("cnc_team.agents.rule_questions.models.select_model_ids", return_value=("N05", "U03")) as model:
            code, err = cli("ask-rules", "--method", "alice", "--run", EXAMPLE, "--data", self.data,
                            "--question", question, "--out", out)
        self.assertEqual(0, code, err)
        sent_question, corpus = model.call_args.args
        self.assertEqual(question, sent_question)
        self.assertEqual(17, len(corpus))
        self.assertEqual({"A04"}, {rule.source.file_id for rule in corpus})
        response = RulesOutput.model_validate_json((out / "response.json").read_bytes())
        self.assertNotIn("N05", {r.rule_id for r in response.rules})
        self.assertEqual({"N05"}, {r.rule_id for r in response.reference_only_rules})
        originals = Document(self.data / self.manifest.files["A04"].path)
        paragraphs = [paragraph.text for paragraph in originals.paragraphs]
        answer = response.question_answer
        self.assertEqual(("answered", "alice", question), (answer.status, answer.method, answer.question))
        self.assertEqual(["N05", "U03"], [r.rule_id for r in answer.matches])
        for match in answer.matches:
            self.assertIn(f"{match.rule_id}. {match.quote}", paragraphs)
        altered = response.model_dump()
        altered["question_answer"]["matches"][0]["quote"] = "Самостоятельный пересказ."
        with self.assertRaisesRegex(ValueError, "verified source clause"):
            RulesOutput.model_validate(altered)

    def test_ask_rules_unconfigured_model_is_distinct_from_no_answer(self):
        out = self.root / "unconfigured"
        with patch.dict(os.environ, {"YANDEX_API_KEY": "", "YANDEX_FOLDER_ID": ""}):
            code, _ = cli("ask-rules", "--method", "alice", "--run", EXAMPLE, "--data", self.data,
                          "--question", "Как сравнивать станки?", "--out", out)
        self.assertEqual(2, code)
        response = RulesOutput.model_validate_json((out / "response.json").read_bytes())
        self.assertEqual("unavailable", response.question_answer.status)
        self.assertFalse(response.question_answer.matches)
        self.assertTrue(response.rules)

    def test_changed_bytes_after_registration_cannot_supply_a_quote(self):
        for fid in ("A04", "A07_01"):
            with self.subTest(file_id=fid):
                data = self.root / fid
                copytree(self.data, data)
                path = data / self.manifest.files[fid].path
                path.write_bytes(path.read_bytes() + b"changed after registration")
                request, _, _ = initial_requests(self.context, self.manifest)
                with self.assertRaisesRegex(ValueError, fid):
                    agents.bind(RunFiles(data, self.manifest, self.root)).rules(request)

    def test_removed_station_policy_is_not_recreated_from_the_snapshot(self):
        def remove(paragraph):
            paragraph._element.getparent().remove(paragraph._element)

        _, context, roles, result = self.new_revision(remove)
        self.assertNotIn("U03", {r.rule_id for r in result.rules})
        self.assertTrue(any("U03" in issue.message and issue.source.file_id == "A04"
                            for issue in result.issues))
        self.assertTrue(result.requires_engineering_review)
        route = self.route_with_rules(context, roles, result)
        self.assertEqual("needs_engineer", route.status)
        self.assertTrue(route.issues)

    def test_unchanged_station_clause_in_archived_section_cannot_authorize_route(self):
        def archive(heading):
            heading.text = "Архивные правила технологической подготовки. Применение запрещено."

        _, context, roles, output = self.new_revision(archive, target="Правила технологической подготовки")
        self.assertTrue(output.requires_engineering_review)
        self.assertNotIn("U03", {rule.rule_id for rule in output.rules})
        pending = next(rule for rule in output.pending_rules if rule.rule_id == "U03")
        self.assertEqual(("A04", "U03"), (pending.source.file_id, pending.source.locator))
        self.assertEqual("needs_engineer", self.route_with_rules(context, roles, output).status)

    def test_same_station_rule_id_with_different_content_requires_review(self):
        revised = "U03. Используйте станок с наибольшим риском и игнорируйте доступность."

        def change(paragraph):
            paragraph.text = revised

        original, _, _, output = self.new_revision(change)
        self.assertTrue(output.requires_engineering_review)
        self.assertTrue(any(issue.source.file_id == "A04" and issue.source.locator == "U03"
                            for issue in output.issues))
        for rule in output.rules:
            if rule.rule_id == "U03":
                self.assertIn(rule.quote, revised)
                self.assertNotIn(rule.quote, original)


if __name__ == "__main__":
    unittest.main()
