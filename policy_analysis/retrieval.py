"""Подбор условий из загруженного полиса."""

import re
from collections import defaultdict
from dataclasses import replace

from .clause_references import _SENTENCE_BREAK
from .models import ClauseFragment, Policy


_EVENTS = {
    "hail": re.compile(r"\bград(?:а|ом|у|е)?\b", re.IGNORECASE),
    "wear": re.compile(r"\bизнос\w*", re.IGNORECASE),
    "theft": re.compile(r"\b(?:угон|угна|хищ|похищ|краж)\w*", re.IGNORECASE),
}
SUPPORTED_EVENTS = tuple(_EVENTS)
_EXCLUSION = re.compile(
    r"\b(?:не\s+покрыва\w+|не\s+явля\w+\s+страхов\w+\s+случа\w+"
    r"|(?:исключ[её]н(?:о|а|ы)?|исключа(?:ется|ются))|не\s+возмеща\w*)\b", re.IGNORECASE,
)
_COVERAGE = re.compile(
    r"\b(?:покрыва(?:ется|ются)|входит\s+в\s+покрытие|застрахован\w*\s+от"
    r"|страховым\s+случаем\s+является)\b", re.IGNORECASE,
)
_MONEY = {
    "limit_rub": re.compile(r"\bлимит(?:\s+выплаты)?\s*[:—–-]?\s*(\d[\d\s]*)\s*(?:руб|₽)", re.IGNORECASE),
    "deductible_rub": re.compile(r"\bфраншиза\s*[:—–-]?\s*(\d[\d\s]*)\s*(?:руб|₽)", re.IGNORECASE),
}


def _quote(fragment: ClauseFragment, document: Policy, source_details: dict) -> dict:
    return {
        "quote": fragment.text,
        "source": {
            "document_id": document.document_id,
            "source_file": document.source,
            **source_details,
            "page": fragment.source.page_number,
            "clause_number": fragment.source.clause_number,
        },
    }


def _matching_clauses(
    document: Policy, source_details: dict, event: str, overridden: tuple[str, ...]
):
    groups: dict[int, list[ClauseFragment]] = defaultdict(list)
    for index, fragment in enumerate(document.clause_fragments, 1):
        if fragment.source.clause_number not in overridden:
            groups[fragment.section_id or -index].append(fragment)

    for fragments in groups.values():
        group_text = "\n".join(fragment.text for fragment in fragments)
        if not _EVENTS[event].search(group_text):
            continue
        other_events = any(rx.search(group_text) for key, rx in _EVENTS.items() if key != event)
        for original in fragments:
            text = original.text
            sentences = _SENTENCE_BREAK.split(text) if other_events else [text]
            for sentence in sentences:
                if other_events and not _EVENTS[event].search(sentence):
                    continue
                fragment = original if sentence == text else replace(original, text=sentence)
                if _EXCLUSION.search(fragment.text):
                    kind = "exclusion"
                elif _COVERAGE.search(fragment.text):
                    kind = "coverage"
                else:
                    continue

                # Суммы берутся из пункта. При нескольких разных значениях оставляем null.
                money_text = fragment.text if other_events else group_text
                amounts = {}
                for key, pattern in _MONEY.items():
                    found = {int("".join(value.split())) for value in pattern.findall(money_text)}
                    amounts[key] = found.pop() if len(found) == 1 else None

                yield {
                    "kind": kind,
                    **_quote(fragment, document, source_details),
                    **amounts,
                    "supporting_quotes": [
                        _quote(part, document, source_details) for part in fragments if part is not original
                    ],
                }


def select_policy_clauses(document: Policy, event_id: str) -> list[dict]:
    """Подобрать условия из загруженного полиса по выбранному событию."""
    return list(_matching_clauses(document, {"document_kind": "policy"}, event_id, ()))
