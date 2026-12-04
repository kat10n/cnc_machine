"""Read the numbered clauses and form instructions from the registered DOCX sources."""
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
import re
from zipfile import BadZipFile

from docx import Document
from docx.document import Document as WordDocument
from docx.opc.exceptions import PackageNotFoundError
from docx.table import Table
from docx.text.paragraph import Paragraph
from lxml.etree import XMLSyntaxError

from ..contracts import Issue, SourceRef


@dataclass(frozen=True)
class Section:
    rule_id: str
    text: str
    heading: str
    source: SourceRef


# IDs address the actual paragraph; they carry no decision about applicability.
_ID = r"[A-ZА-ЯЁ][A-ZА-ЯЁ0-9_-]*\d[A-ZА-ЯЁ0-9_-]*"
_LABEL = re.compile(rf"^({_ID})\s*(?:[.):]|[—–])\s*(.*)$", re.DOTALL)
_NEXT_LABEL = re.compile(rf"\n(?=[ \t]*{_ID}\s*(?:[.):]|[—–]))")
# The released A04 starts with an unnumbered, purely descriptive preface.
# If it changes, pass the paragraph to the technologist like any unlabelled text.
_PREFACE_DIGEST = "7bd980909fc5ff96c8f893b8d2d6067ef2a7674030ecf84bdfd5047378e85a0f"
_FORM_NAMES = {
    "маршрутная карта (мк)": "FORM-MK",
    "операционная карта (ок)": "FORM-OK",
    "ок технического контроля": "FORM-QC",
    "операционная карта технического контроля": "FORM-QC",
    "карта эскизов (кэ)": "FORM-KE",
}
_REQUIRED_FORMS = {"FORM-MK", "FORM-OK", "FORM-QC"}


def _document(raw: bytes, file_id: str) -> WordDocument:
    try:
        return Document(BytesIO(raw))
    except (BadZipFile, PackageNotFoundError, KeyError, ValueError, XMLSyntaxError, OSError) as exc:
        raise ValueError(f"{file_id}: не удалось открыть документ Word (.docx).") from exc


def _heading(paragraph: Paragraph) -> bool:
    return (paragraph.style.style_id or "").casefold().startswith(("heading", "заголовок"))


def _normal(text: str) -> str:
    return " ".join(text.casefold().replace("ё", "е").split())


def _add(sections: dict[str, Section], entry: Section) -> None:
    if entry.rule_id in sections:
        raise ValueError(f"{entry.source.file_id}: неоднозначный идентификатор {entry.rule_id} "
                         f"({sections[entry.rule_id].source.locator}, {entry.source.locator}).")
    sections[entry.rule_id] = entry


def _issue(file_id: str, locator: str, description: str) -> Issue:
    return Issue(code="RULE_SOURCE_UNCLEAR", message=f"{file_id}, {locator}: {description}",
                 source=SourceRef(file_id=file_id, locator=locator))


def _clauses(doc: WordDocument, file_id: str, sections: dict[str, Section], questions: list[Issue]) -> None:
    heading = ""
    paragraph_number = 0
    table_number = 0
    found = False
    for block in doc.iter_inner_content():
        if isinstance(block, Table):
            table_number += 1
            rows = block.rows
            # A numbered clause may also occupy two cells (ID | text).
            for number, row in enumerate(rows, start=1):
                cells = [cell.text.strip() for cell in row.cells]
                if not any(cells):
                    continue
                key = cells[0].rstrip(".:)")
                if len(cells) == 2 and re.fullmatch(_ID, key) and cells[1]:
                    _add(sections, Section(key, cells[1], heading, SourceRef(file_id=file_id, locator=key)))
                    found = True
                elif number != 1 or not any(_normal(c) in {"id", "код", "пункт", "номер пункта"} for c in cells):
                    questions.append(_issue(file_id, f"таблица {table_number}, строка {number}",
                                            "уточните обозначение и текст пункта."))
            continue
        paragraph_number += 1
        text = block.text.strip()
        if not text or block.style.style_id in {"Title", "Subtitle"}:
            continue
        if _heading(block) and not _LABEL.match(text):
            heading = text
            continue
        if not heading and not found and sha256(text.encode("utf-8")).hexdigest() == _PREFACE_DIGEST:
            continue
        # A Word soft break can wrap a clause or start a new numbered point.
        # Split only at the latter; preserve all line breaks inside the quote.
        for part in _NEXT_LABEL.split(text):
            match = _LABEL.fullmatch(part.strip())
            if not match:
                questions.append(_issue(file_id, f"абзац {paragraph_number}", "сверьте текст без обозначения пункта."))
                continue
            key, quote = match.groups()
            if not quote.strip():
                questions.append(_issue(file_id, key, "отсутствует текст требования."))
                continue
            _add(sections, Section(key, quote.strip(), heading, SourceRef(file_id=file_id, locator=key)))
            found = True
    if not found:
        questions.append(_issue(file_id, "Документ", "в нормативном документе не найдено ни одного обозначенного пункта."))


def _form_instructions(doc: WordDocument, file_id: str, include_sketch: bool,
                       sections: dict[str, Section], questions: list[Issue]) -> None:
    heading = ""
    number = 0
    present = set()
    for block in doc.iter_inner_content():
        if isinstance(block, Paragraph):
            if _heading(block):
                heading = block.text.strip()
            continue
        number += 1
        # The issued templates also contain completed cards and examples with
        # numerical results. Only the instruction table has this scope and header.
        if _normal(heading) != "как заполнять карты":
            continue
        rows = block.rows
        if not rows or [_normal(c.text) for c in rows[0].cells] != ["документ", "что внести в форму"]:
            continue
        for row_number, row in enumerate(rows[1:], start=2):
            cells = [cell.text.strip() for cell in row.cells]
            if not any(cells):
                continue
            name = cells[0]
            locator = f"{heading} / таблица {number} / строка {row_number} ({name})"
            key = _FORM_NAMES.get(_normal(name))
            if not key or len(cells) != 2 or not cells[1]:
                questions.append(_issue(file_id, locator, "уточните вид формы и требования к заполнению."))
                continue
            if key == "FORM-KE" and not include_sketch:
                continue
            _add(sections, Section(key, cells[1], name, SourceRef(file_id=file_id, locator=locator)))
            present.add(key)
    required = _REQUIRED_FORMS | ({"FORM-KE"} if include_sketch else set())
    for key in sorted(required - present):
        questions.append(_issue(file_id, "Как заполнять карты", f"в таблице инструкций не найдена строка формы {key}."))


def read_sections(a04: bytes, forms: bytes, *, include_sketch: bool = False,
                  rules_file: str = "A04", forms_file: str = "A07_01") -> tuple[tuple[Section, ...], tuple[Issue, ...]]:
    """Keep exact source strings and original clause IDs. Return uncertainties separately."""
    sections: dict[str, Section] = {}
    questions: list[Issue] = []
    _clauses(_document(a04, rules_file), rules_file, sections, questions)
    _form_instructions(_document(forms, forms_file), forms_file, include_sketch, sections, questions)
    return tuple(sections.values()), tuple(questions)
