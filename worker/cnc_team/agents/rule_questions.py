"""Справочный поиск по проверенным пунктам A04. Текст ответа всегда берётся из Word."""
from collections import Counter
from math import log
import re

from ..contracts import Rule, RuleQuestionAnswer, RuleQuestionMethod
from . import _question_models as models


SEARCH_VERSION = "keyword-tfidf-v1"
_STOP = set("а без бы в во для до его ее если есть же за и из или к как какая какие какой "
            "каким ко ли мне можно мы на надо нужно о об от по под при с со у чем через что чтобы это".split())


def _terms(text: str) -> set[str]:
    words = re.findall(r"[а-яa-z0-9]+", text.casefold().replace("ё", "е"))
    # Простой поиск по словам с усечением русских окончаний. Не содержит словаря пунктов A04.
    return {word[:5] if re.fullmatch(r"[а-я]{5,}", word) else word
            for word in words if len(word) > 1 and word not in _STOP}


def _keyword_ids(question: str, candidates: tuple[Rule, ...]) -> tuple[str, ...]:
    query = _terms(question)
    documents = [_terms(rule.quote) for rule in candidates]
    frequencies = Counter(term for document in documents for term in document)
    scores = []
    for rule, terms in zip(candidates, documents):
        shared = query & terms
        if len(shared) < 2:
            continue
        score = sum(log((len(documents) + 1) / (frequencies[t] + 1)) + 1 for t in sorted(shared))
        scores.append((score, rule.rule_id))
    if not scores:
        return ()
    scores.sort(key=lambda pair: (-pair[0], pair[1]))
    # Return at most three near-ties; otherwise keep just the strongest literal match.
    return tuple(rule_id for score, rule_id in scores[:3] if score >= scores[0][0] * 0.85)


def answer_question(method: RuleQuestionMethod, question: str, candidates: tuple[Rule, ...]) -> RuleQuestionAnswer:
    if method == "search":
        model_id, select = SEARCH_VERSION, _keyword_ids
    elif method == "local":
        model_id, select = models.local_model_name(), models.select_local_ids
    elif method == "alice":
        model_id, select = models.ALICE_MODEL, models.select_model_ids
    else:
        raise ValueError("Выберите метод search, local или alice.")
    common = dict(question=question, method=method, model_id=model_id)
    try:
        ids = select(question, candidates)
    except models.InvalidResponse as exc:
        return RuleQuestionAnswer(**common, status="invalid_response", note=str(exc))
    except models.SelectionError as exc:
        return RuleQuestionAnswer(**common, status="unavailable", note=str(exc))
    by_id = {r.rule_id: r for r in candidates}
    matches = tuple(by_id[rule_id] for rule_id in ids)
    if matches:
        return RuleQuestionAnswer(**common, status="answered", matches=matches)
    return RuleQuestionAnswer(**common, status="no_answer", note="Метод не нашёл ответа среди проверенных пунктов A04.")
