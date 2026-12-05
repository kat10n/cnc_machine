"""Сравнить ответы по пунктам A04 с двадцатью размеченными вопросами технолога."""
from __future__ import annotations

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import perf_counter

from pydantic import TypeAdapter

from .__main__ import read_run
from .agents import _question_models, rule_questions, rules
from .contracts import Record, Rule, Text
from .runtime import RunFiles, initial_requests


METHODS = ("search", "local", "alice")


class Example(Record):
    id: Text
    question: Text
    expected_ids: tuple[Text, ...]


def read_questions(raw: bytes, allowed: set[str]) -> tuple[Example, ...]:
    examples = TypeAdapter(tuple[Example, ...]).validate_json(raw)
    if len(examples) != 20:
        raise ValueError("В наборе должно быть ровно 20 вопросов.")
    if (len({item.id for item in examples}) != len(examples)
            or len({" ".join(item.question.casefold().split()) for item in examples}) != len(examples)):
        raise ValueError("У каждого примера должны быть уникальные ID и вопрос.")
    for item in examples:
        expected = set(item.expected_ids)
        if len(expected) != len(item.expected_ids) or not expected <= allowed:
            raise ValueError(f"{item.id}: эталон содержит повтор или неизвестный пункт A04.")
    if not any(not item.expected_ids for item in examples) or not any(len(item.expected_ids) > 1 for item in examples):
        raise ValueError("Нужны вопросы без ответа в A04 и вопросы с несколькими подходящими пунктами.")
    return examples


def load_corpus(run: Path, data: Path) -> tuple[tuple[Rule, ...], dict]:
    context, manifest = read_run(run)
    request, _, _ = initial_requests(context, manifest)
    extracted = rules.extract(request, files=RunFiles(data.resolve(), manifest, run))
    if extracted.requires_engineering_review:
        raise ValueError("Редакция нормативов требует сверки: " + "; ".join(extracted.questions))
    corpus = rules.question_corpus(extracted, request.rules_file)
    if not corpus or len({rule.rule_id for rule in corpus}) != len(corpus):
        raise ValueError("Для сравнения требуется непустой перечень уникальных пунктов A04.")
    material = json.dumps([[rule.rule_id, rule.quote] for rule in corpus],
                          ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return corpus, {
        "part_id": context.part_id, "run_id": str(context.run_id), "dataset_version": context.dataset_version,
        "file_id": request.rules_file, "source_sha256": manifest.files[request.rules_file].sha256,
        "extractor_version": extracted.extractor_version, "candidate_ids": [rule.rule_id for rule in corpus],
        "candidates_sha256": sha256(material).hexdigest(),
    }


def score(rows: list[dict]) -> dict:
    valid = [row for row in rows if row["status"] in ("answered", "no_answer")]
    metrics = None
    if valid:
        tp = fp = fn = exact = false_answers = no_answer_cases = 0
        for row in valid:
            expected, predicted = set(row["expected_ids"]), set(row["predicted_ids"])
            tp += len(expected & predicted)
            fp += len(predicted - expected)
            fn += len(expected - predicted)
            exact += int(expected == predicted)
            no_answer_cases += int(not expected)
            false_answers += int(not expected and bool(predicted))
        metrics = {
            "tp": tp, "fp": fp, "fn": fn,
            "micro_precision": tp / (tp + fp) if tp + fp else None,
            "micro_recall": tp / (tp + fn) if tp + fn else None,
            "exact_matches": exact, "exact_rate_on_completed": exact / len(valid),
            "exact_rate_on_all": exact / len(rows),
            "no_answer_cases_completed": no_answer_cases, "false_answers_on_no_answer_cases": false_answers,
        }
    return {"completed": len(valid), "total": len(rows), "coverage": len(valid) / len(rows),
            "status_counts": dict(Counter(row["status"] for row in rows)), "metrics": metrics}


def run_method(method: str, examples: tuple[Example, ...], corpus: tuple[Rule, ...]) -> dict:
    by_id = {rule.rule_id: rule for rule in corpus}
    rows = []
    config_problem = None
    model_id = None
    if method == "alice":
        model_id = _question_models.ALICE_MODEL
        try:
            _question_models.check_config()
        except _question_models.Unconfigured as exc:
            config_problem = str(exc)
    for item in examples:
        row = {"id": item.id, "question": item.question, "expected_ids": list(item.expected_ids),
               "predicted_ids": None, "elapsed_ms": None}
        if config_problem is not None:
            row["status"] = "not_configured"
        else:
            start = perf_counter()
            response = rule_questions.answer_question(method, item.question, corpus)
            row["elapsed_ms"] = round((perf_counter() - start) * 1000, 3)
            predicted = [rule.rule_id for rule in response.matches]
            valid_status = response.status in ("answered", "no_answer", "unavailable", "invalid_response")
            if (response.question != item.question or response.method != method or not valid_status
                    or (response.status == "answered") != bool(predicted)
                    or len(set(predicted)) != len(predicted)
                    or any(by_id.get(rule.rule_id) != rule for rule in response.matches)):
                row.update(status="invalid_response", note="Ответ не соответствует вопросу, методу или пунктам A04.")
            else:
                model_id = response.model_id
                row["status"] = response.status
                if response.status in ("answered", "no_answer"):
                    row["predicted_ids"] = predicted
                elif response.note:
                    row["note"] = response.note
        rows.append(row)
    result = {"method": method, "model_id": model_id, **score(rows), "questions": rows}
    if config_problem is not None:
        result["note"] = config_problem
    return result


def evaluate(run: Path, data: Path, questions: Path, methods: list[str]) -> dict:
    if not methods or len(set(methods)) != len(methods) or not set(methods) <= set(METHODS):
        raise ValueError("Укажите каждый метод сравнения один раз: search, local, alice.")
    corpus, source = load_corpus(run, data)
    raw = questions.read_bytes()
    examples = read_questions(raw, {rule.rule_id for rule in corpus})
    return {"version": 1, "corpus": source, "questions_sha256": sha256(raw).hexdigest(),
            "methods": {method: run_method(method, examples, corpus) for method in methods}}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True, help="Каталог с context.json и manifest.json")
    parser.add_argument("--data", type=Path, required=True, help="Распакованный комплект участника")
    parser.add_argument("--questions", type=Path, required=True, help="JSON из 20 размеченных вопросов")
    parser.add_argument("--methods", nargs="+", choices=METHODS, default=["search"],
                        help="По умолчанию только автономный поиск. alice отправляет вопросы и пункты A04 в AI Studio.")
    parser.add_argument("--out", type=Path, required=True, help="Новый файл JSON для отчёта")
    args = parser.parse_args(argv)
    try:
        if args.out.exists():
            raise ValueError(f"Файл отчёта уже существует: {args.out}")
        args.out.parent.mkdir(parents=True, exist_ok=True)
        report = evaluate(args.run, args.data, args.questions, args.methods)
        # Only publish a complete report; concurrent runs cannot overwrite one another.
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=args.out.parent) as temp:
            json.dump(report, temp, ensure_ascii=False, indent=2, allow_nan=False)
            temp.write("\n")
            temp.flush()
            args.out.hardlink_to(temp.name)
    except (OSError, ValueError) as exc:
        parser.exit(2, f"Ошибка сравнения: {exc}\n")
    for method, result in report["methods"].items():
        print(f"{method}: обработано {result['completed']} из {result['total']}.")
    print(args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
