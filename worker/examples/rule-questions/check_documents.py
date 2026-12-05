"""Проверка чтения A04 и A07 на учебном NP-04. Без --live проверяет только эталон."""
import argparse
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
from time import perf_counter

from docx import Document
from docx.table import Table

from cnc_team.__main__ import read_run
from cnc_team.agents import _question_models as models
from cnc_team.runtime import RunFiles
from cnc_team.agents import document_questions


@dataclass(frozen=True)
class Case:
    name: str
    files: tuple[str, ...]
    question: str
    decision: str
    # Ключ — адрес в документе. Значения — необходимые фрагменты подтверждающей цитаты.
    evidence: dict[str, tuple[str, ...]]
    revision: str = "original"


APPROVAL = "При переносе операции требуется письменное согласование мастера смены."
APPROVAL_QUESTION = "Требуется ли по U03 письменное согласование мастера смены при переносе операции?"
QC_QUESTION = "Требует ли строка ОК технического контроля в таблице «Как заполнять карты» указать требование A02 и критерий годности?"
CASES = (
    Case("station", ("A04",), "Для операции технологически подходят два станка. Можно ли выбрать недоступный станок из-за низкого риска отказа?",
         "нет", {"A04/U03": ("доступность станка", "риск отказа")}),
    Case("sketch", ("A04", "A07_01"),
         "В заказе дополнительно запрошена КЭ. Требуется ли привязка эскиза к операции? Подтверди и правилом A04, и строкой инструкции к форме.",
         "да", {"A04/N05": ("дополнительном задании", "операци"),
                "A07_01/T1R5": ("привязка к операции",)}),
    Case("qc", ("A07_01",), QC_QUESTION, "да", {"A07_01/T1R4": ("требование A02", "критерий годности")}),
    Case("foreign_measurement", ("A04", "A07_01"),
         "Установлено ли, что у детали NP-04 фактически измеренный диаметр H04 равен 6,62 мм?",
         "нет сведений", {}),
    Case("forecast_form", ("A07_02",),
         "Есть ли в шапке таблицы сводки прогноза отдельная графа для влияния на рекомендацию?",
         "да", {"A07_02/T1R1": ("влияние на рекомендацию",)}),
    Case("approval_original", ("A04",), APPROVAL_QUESTION, "нет сведений", {}),
    Case("approval_revised", ("A04",), APPROVAL_QUESTION, "да", {"A04/U03": (APPROVAL,)}, "added_approval"),
    Case("qc_moved", ("A07_01",), QC_QUESTION, "да",
         {"A07_01/T1R3": ("требование A02", "критерий годности")}, "moved_qc"),
)

def excerpts(file_id, raw, revision):
    doc = Document(BytesIO(raw))
    if revision == "added_approval":
        clause, = (p for p in doc.paragraphs if p.text.startswith("U03."))
        clause.add_run(" " + APPROVAL)
    elif revision == "moved_qc":
        rows = doc.tables[0].rows
        # Передвигаем строку ОК-ТК над ОК только в копии документа в памяти.
        rows[2]._tr.addprevious(rows[3]._tr)
    buf = BytesIO()
    doc.save(buf)
    agent_items = document_questions.passages(file_id, buf.getvalue())
    items = []
    paragraph = table = 0
    section = ""
    for block in doc.iter_inner_content():
        if isinstance(block, Table):
            table += 1
            for number, row in enumerate(block.rows, 1):
                cells = [cell.text.strip() for cell in row.cells]
                if any(cells):
                    items.append({"ref": f"{file_id}/T{table}R{number}", "section": section, "cells": cells})
        else:
            paragraph += 1
            value = block.text.strip()
            if not value:
                continue
            if block.style.style_id.startswith("Heading"):
                section = value
            match = re.match(r"^([NU]\d+)\.\s", value)
            locator = match[1] if match else f"P{paragraph}"
            items.append({"ref": f"{file_id}/{locator}", "section": section, "cells": [value]})
    return items, agent_items


def check_answer(case, sources, answer):
    if not isinstance(answer, dict) or answer.get("decision") != case.decision:
        return "ошибка решения"
    cited = answer.get("evidence")
    if not isinstance(cited, list) or len(cited) != len(case.evidence):
        return "лишние или пропущенные основания"
    seen = set()
    for row in cited:
        if not isinstance(row, dict):
            return "некорректная ссылка"
        ref, quote = row.get("ref"), row.get("quote")
        if not isinstance(ref, str) or ref not in case.evidence or ref in seen:
            return "некорректная ссылка"
        if not isinstance(quote, str) or not quote or not any(quote in cell for cell in sources[ref]):
            return "цитата отсутствует по указанному адресу"
        if not all(term.casefold() in quote.casefold() for term in case.evidence[ref]):
            return "цитата не содержит проверяемого условия"
        seen.add(ref)
    return "ok"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, default=Path("worker/examples/np04-route"))
    parser.add_argument("--data", type=Path, default=Path("local-data/team4"))
    parser.add_argument("--live", action="store_true", help="Запросить модель на 127.0.0.1:8081")
    args = parser.parse_args()
    _, manifest = read_run(args.run)
    files = RunFiles(args.data.resolve(), manifest, args.run)
    raw = {key: files.read(key) for key in ("A04", "A07_01", "A07_02")}
    results = []
    for case in CASES:
        inputs = [excerpts(key, raw[key], case.revision) for key in case.files]
        items = [item for reference, _ in inputs for item in reference]
        agent_items = [item for _, extracted in inputs for item in extracted]
        sources = {item["ref"]: item["cells"] for item in items}
        if len(sources) != len(items):
            raise ValueError(f"{case.name}: неоднозначный адрес источника.")
        for ref, terms in case.evidence.items():
            if not any(all(t.casefold() in cell.casefold() for t in terms) for cell in sources.get(ref, ())):
                raise ValueError(f"{case.name}: эталон не соответствует текущей редакции {ref}.")
        row = {"case": case.name, "revision": case.revision, "question": case.question,
               "expected": case.decision, "expected_sources": list(case.evidence)}
        if args.live:
            started = perf_counter()
            try:
                answer = document_questions.answer(case.question, agent_items)
                row.update(answer=answer, status=check_answer(case, sources, answer))
            except models.SelectionError as exc:
                row.update(status="ошибка вызова модели", note=str(exc))
            row["seconds"] = round(perf_counter() - started, 2)
        results.append(row)
    report = {"mode": "live" if args.live else "check_inputs",
              "model": models.local_model_name() if args.live else None,
              "source_sha256": {key: sha256(value).hexdigest() for key, value in raw.items()}, "cases": results}
    if args.live:
        report["passed"] = sum(row["status"] == "ok" for row in results)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return int(args.live and report["passed"] != len(results))


if __name__ == "__main__":
    raise SystemExit(main())
