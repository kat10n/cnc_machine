"""Проверки HTTP-контракта и сквозной обработки NP-04."""
import csv
from io import BytesIO, StringIO
import struct
from importlib.util import find_spec
import os
import re
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from docx import Document
from fastapi.testclient import TestClient

from cnc_team.worker import process_next
from cnc_team.run_store import RunStore
from api.main import create_app


FIXTURE = Path(__file__).resolve().parents[1] / "worker/examples/np04-route"
PREFIX = "/api/v1/runs"


class APIContractTests(unittest.TestCase):
    def test_queue_deduplication_and_invalid_archive(self):
        with TemporaryDirectory() as tmp, TestClient(create_app(Path(tmp))) as client:
            fields = {"part_id": "NP-04", "revision": "test"}
            files = {"bundle": ("input.zip", b"PK\x05\x06")}
            headers = {"Idempotency-Key": "one-request"}
            first = client.post(PREFIX, data=fields, files=files, headers=headers)
            self.assertEqual(202, first.status_code)
            link = first.headers["location"]
            replay = client.post(PREFIX, data=fields, files=files, headers=headers)
            self.assertEqual(link, replay.headers["location"])
            conflict = client.post(PREFIX, data={**fields, "revision": "other"}, files=files, headers=headers)
            self.assertEqual(409, conflict.status_code)
            conflict = client.post(PREFIX, data={**fields, "include_sketches": "true"}, files=files, headers=headers)
            self.assertEqual(409, conflict.status_code)
            self.assertEqual(409, client.get(link + "/result").status_code)
            self.assertEqual(409, client.get(link + "/documents.zip").status_code)
            bad = client.post(PREFIX, data=fields, files={"bundle": ("file.txt", b"no zip")})
            self.assertEqual(422, bad.status_code)

    def test_worker_rejects_archive_traversal(self):
        archive = BytesIO()
        with ZipFile(archive, "w") as zipped:
            zipped.writestr("../escaped.txt", "outside snapshot")
        with TemporaryDirectory() as tmp, TestClient(create_app(Path(tmp))) as client:
            response = client.post(PREFIX, data={"part_id": "NP-04", "revision": "test"},
                                   files={"bundle": ("invalid.zip", archive.getvalue())})
            self.assertEqual(202, response.status_code)
            self.assertTrue(process_next(RunStore(Path(tmp)), FIXTURE))
            status = client.get(response.headers["location"]).json()
            self.assertEqual(("failed", "INVALID_DATA"), (status["status"], status["error_code"]))
            self.assertEqual(404, client.get(response.headers["location"] + "/documents.zip").status_code)
            self.assertFalse(any(Path(tmp).rglob("escaped.txt")))

    @unittest.skipUnless(os.environ.get("CNC_TEAM_DATA"), "Нужен ZIP NP-04 из комплекта участника")
    def test_real_step_word_and_recalculation_survive_api_restart(self):
        archive = Path(os.environ["CNC_TEAM_DATA"]).read_bytes()
        for mode in ("live", "fixture"):
            with self.subTest(mode=mode):
                self.check_recalculation(archive, mode)

    @unittest.skipUnless(os.environ.get("CNC_TEAM_DATA") and find_spec("numpy"),
                         "Нужны комплект участника и зависимости worker[telemetry]")
    def test_repacked_bundle_with_optional_dat_supports_download_and_recalculation(self):
        archive = BytesIO()
        signal = struct.pack("<BII2d", 0xA1, 25, 2, -1., 1.)
        record = struct.pack("<BI", 0xA0, 15227).ljust(15227, bytes(1))
        record += struct.pack("<BII", 1, 9, 0) + signal + bytes(5)
        with ZipFile(os.environ["CNC_TEAM_DATA"]) as original, ZipFile(archive, "w") as bundle:
            for entry in original.infolist():
                if entry.is_dir():
                    continue
                name = PurePosixPath(entry.filename).name
                target = name if name.startswith("NP-04") else f"Материалы цеха/Выпуск 1/{name}"
                bundle.writestr(target, original.read(entry))
            bundle.writestr("Данные с приборов/Смена 1/контроль.DAT", record)
        with TemporaryDirectory() as tmp, TestClient(create_app(Path(tmp))) as client:
            request = client.post(PREFIX, data={"part_id": "NP-04", "revision": "dat-test"},
                                  files={"bundle": ("part.zip", archive.getvalue())})
            self.assertEqual(202, request.status_code, request.text)
            store = RunStore(Path(tmp))
            self.assertTrue(process_next(store, FIXTURE))
            base = request.headers["location"]
            result = client.get(base + "/result").json()
            summary, = [d for d in result["documents"] if d["kind"] == "vibration_summary"]
            self.assertEqual([], summary["operation_numbers"])
            response = client.get(base + "/artifacts/" + summary["artifact_id"])
            self.assertEqual(200, response.status_code)
            archive = client.get(base + "/documents.zip")
            self.assertEqual("application/zip", archive.headers["content-type"])
            self.assertIn("attachment", archive.headers["content-disposition"])
            self.assertEqual(archive.content, client.get(base + "/documents.zip").content)
            with ZipFile(BytesIO(archive.content)) as documents:
                self.assertCountEqual(documents.namelist(), [item["artifact_id"] for item in result["documents"]])
                for name in documents.namelist():
                    self.assertEqual(documents.read(name), client.get(base + "/artifacts/" + name).content)
            _, channel = list(csv.reader(StringIO(response.content.decode("utf-8-sig"))))
            self.assertEqual(["A", "2", "-1", "1", "0", "1", "1", "-2"], channel[2:])

            change = client.post(base + "/recalculations",
                                 files={"change": ("change.csv", b"machine_id,available\nM01,no\n")})
            self.assertEqual(202, change.status_code)
            self.assertTrue(process_next(store, FIXTURE))
            replay = client.get(change.headers["location"] + "/artifacts/vibration.csv")
            self.assertEqual(200, replay.status_code)
            self.assertEqual(response.content, replay.content)

    def check_recalculation(self, archive, mode):
        change = b"machine_id,available,scenario,note\nM01,no,REPLAY,Test\n"
        check_sketches = find_spec("reportlab") is not None
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = RunStore(root)
            with TestClient(create_app(root, allow_fixtures=mode == "fixture")) as client:
                fields = {"part_id": "NP-04", "revision": "training", "include_sketches": str(check_sketches).lower()}
                if mode == "fixture":
                    fields["mode"] = mode
                first = client.post(PREFIX, data=fields,
                                    files={"bundle": ("NP-04.zip", archive)})
                self.assertEqual(202, first.status_code, first.text)
                self.assertTrue(process_next(store, FIXTURE))
                base = first.headers["location"]
                second = client.post(base + "/recalculations", files={"change": ("A10_03.csv", change)})
                self.assertEqual(202, second.status_code, second.text)
                self.assertTrue(process_next(store, FIXTURE))
                child = second.headers["location"]

            with TestClient(create_app(root)) as restarted:
                for url, machine in ((base, "M01"), (child, "M02")):
                    result = restarted.get(url + "/result").json()
                    self.assertEqual("completed", result["run"]["status"], result)
                    self.assertEqual(mode, result["run"]["mode"])
                    forecast = result["forecast"]
                    self.assertEqual(24, forecast["horizon_hours"])
                    self.assertEqual({"M01", "M02", "M03"}, {r["machine_id"] for r in forecast["risks"]})
                    if mode == "live":
                        self.assertIn("L2-регрессия", forecast["model_version"])
                    self.assertIn("U03", {rule["rule_id"] for rule in result["rules"]["rules"]})
                    self.assertEqual("A04", next(rule for rule in result["rules"]["rules"]
                                                 if rule["rule_id"] == "U03")["source"]["file_id"])
                    answer = restarted.post(url + "/rule-questions", json={
                        "question": "Как проверить доступность станка?", "method": "search"})
                    self.assertEqual(200, answer.status_code, answer.text)
                    self.assertEqual(["U03"], [rule["rule_id"] for rule in
                                                answer.json()["question_answer"]["matches"]])
                    route = {row["operation"]["operation_code"]: row for row in result["operations"]}
                    pocket = route["OP30"]["operation"]
                    self.assertEqual(machine, pocket["workstation_id"])
                    m03 = next(row for row in pocket["candidates"] if row["workstation_id"] == "M03")
                    self.assertEqual(("OPERATION_UNSUPPORTED", None), (m03["code"], m03["risk"]))
                    detail = route["OP60"]
                    if check_sketches:
                        self.assertTrue(result["run"]["include_sketches"])
                        self.assertEqual([], result["sketch_issues"])
                        for code in ("OP30", "OP60"):
                            item = route[code]
                            sketch = next(doc for doc in item["documents"] if doc["kind"] == "sketch")
                            self.assertEqual([item["operation"]["number"]], sketch["operation_numbers"])
                            body = restarted.get(url + "/artifacts/" + sketch["artifact_id"])
                            self.assertEqual(200, body.status_code)
                            self.assertTrue(body.content.startswith(b"%PDF-"))
                            from pypdf import PdfReader
                            pages = PdfReader(BytesIO(body.content)).pages
                            self.assertEqual(len(pages), 1)
                            labels = {line.strip() for line in pages[0].extract_text().splitlines()}
                            self.assertTrue({"Б", "В"} <= labels)
                            self.assertIn("Ra 3,2" if code == "OP30" else "Ra 1,6", labels)
                            # An A07 portrait sheet is a regression; form 7 is landscape A4.
                            page_boxes = re.findall(rb"/MediaBox\s*\[\s*0\s+0\s+([\d.]+)\s+([\d.]+)\s*\]", body.content)
                            self.assertTrue(page_boxes)
                            for width, height in page_boxes:
                                self.assertAlmostEqual(float(width) * 25.4 / 72, 297, places=2)
                                self.assertAlmostEqual(float(height) * 25.4 / 72, 210, places=2)
                            operation_card = next(doc for doc in item["documents"] if doc["kind"] == "operation_card")
                            word = Document(BytesIO(restarted.get(url + "/artifacts/" + operation_card["artifact_id"]).content))
                            targets = [rel.target_ref for rel in word.part.rels.values() if rel.is_external]
                            self.assertIn(sketch["artifact_id"], targets)
                    check = next(row for row in detail["inspections"] if row["requirement_id"] == "RQ-25")
                    self.assertEqual((10.0, 10.015, "INS-04", "Подлежит измерению"),
                                     (check["lower"], check["upper"], check["instrument_id"], check["conclusion"]))
                    card = next(doc for doc in detail["documents"] if doc["kind"] == "inspection_card")
                    downloaded = restarted.get(url + "/artifacts/" + card["artifact_id"])
                    self.assertEqual(200, downloaded.status_code)
                    word = Document(BytesIO(downloaded.content))
                    row = next(r for r in word.tables[0].rows if "RQ-25" in r.cells[1].text)
                    self.assertEqual("10,000–10,015 мм", row.cells[2].text)
                    self.assertIn("INS-04", row.cells[3].text)
                    self.assertEqual("Подлежит измерению", row.cells[4].text)
                    self.assertIn(b"RQ-25", restarted.get(url + "/sources/A02").content)
                diff = restarted.get(child + "/comparison").json()
                pocket = next(row for row in diff["changes"]
                              if row["after"] and row["after"]["operation"]["operation_code"] == "OP30")
                self.assertEqual(pocket["before"]["operation"]["op_uid"], pocket["after"]["operation"]["op_uid"])
                self.assertIn("M01", pocket["reason"])
                self.assertEqual({"M01": False}, diff["availability_changes"])
                excluded = next(row for row in pocket["after"]["operation"]["candidates"]
                                if row["workstation_id"] == "M01")
                self.assertEqual("SHOP_UNAVAILABLE", excluded["code"])
                self.assertEqual(change, restarted.get(child + "/sources/" + excluded["source"]["file_id"]).content)
