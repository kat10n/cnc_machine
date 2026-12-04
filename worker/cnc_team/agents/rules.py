"""Агент 1. Дословные нормативные требования и инструкции к картам выбранной работы."""
from hashlib import sha256

from ..contracts import Issue, Rule, RulesInput, RulesOutput, SourceRef
from ..runtime import RunFiles
from ._reviewed_rules import EXTRACTOR_VERSION, REVIEWED
from ._rule_sources import read_sections
from .rule_questions import answer_question


def extract(request: RulesInput, *, files: RunFiles) -> RulesOutput:
    """Select shop requirements from verified input bytes. Always retain source wording."""
    sections, problems = read_sections(files.read(request.rules_file), files.read(request.forms_file),
                                       rules_file=request.rules_file, forms_file=request.forms_file,
                                       include_sketch=request.include_sketch)
    selected = []
    reference_only = []
    pending = []
    issues = list(problems)

    found = set()
    for section in sections:
        key = section.rule_id
        found.add((section.source.file_id, key))
        entry = REVIEWED.get(key)
        expected_file = request.forms_file if key.startswith("FORM-") else request.rules_file
        wording = " ".join(section.text.split())
        heading = " ".join(section.heading.split())
        fingerprint = sha256(f"{heading}\n{wording}".encode("utf-8")).hexdigest()
        if entry is None or fingerprint != entry[0] or section.source.file_id != expected_file:
            pending.append(Rule(rule_id=key, quote=section.text, applies_to="Требуется сверка применимости",
                                source=section.source))
            message = ("Новый пункт" if entry is None else "Изменены текст, раздел или источник проверенного пункта")
            issues.append(Issue(code="RULE_REVIEW_REQUIRED", message=f"{message} {key}. "
                                "Сверьте влияние на техпроцесс до выпуска карт.", source=section.source))
            continue
        rule = Rule(rule_id=key, quote=section.text, applies_to=entry[1], source=section.source)
        if key == "N05" and not request.include_sketch:
            reference_only.append(rule)
        else:
            selected.append(rule)

    # Формы проверяет сам парсер по шапке таблицы и строкам документов.
    for key in REVIEWED:
        if key.startswith("FORM-") or (key == "N05" and not request.include_sketch):
            continue
        if (request.rules_file, key) not in found:
            issues.append(Issue(code="MISSING_RULE", message=f"{request.rules_file}: отсутствует пункт {key}. "
                                "Уточните актуальную нормативную редакцию.",
                                source=SourceRef(file_id=request.rules_file, locator=key)))

    return RulesOutput(context=request.context, extractor_version=EXTRACTOR_VERSION,
                       rules=tuple(selected), pending_rules=tuple(pending), issues=tuple(issues),
                       questions=tuple(issue.message for issue in issues), reference_only_rules=tuple(reference_only))


def question_corpus(output: RulesOutput, rules_file: str = "A04") -> tuple[Rule, ...]:
    clauses = (r for r in (*output.rules, *output.reference_only_rules) if r.source.file_id == rules_file)
    return tuple(sorted(clauses, key=lambda rule: rule.rule_id))


def run(request: RulesInput, *, files: RunFiles) -> RulesOutput:
    output = extract(request, files=files)
    if request.technologist_question:
        corpus = question_corpus(output, request.rules_file)
        answer = answer_question(request.question_method, request.technologist_question, corpus)
        return output.model_copy(update={"question_answer": answer})
    return output
