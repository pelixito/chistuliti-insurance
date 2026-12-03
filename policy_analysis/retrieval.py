"""Подбор условий для агента из полиса и явно связанных с ним правил."""

import re
from collections import defaultdict
from dataclasses import replace
from pathlib import Path

from .clause_references import _SENTENCE_BREAK
from .models import ClauseFragment, Policy, SourceReference
from .pdf_ingestion import PdfInputError
from .registry import RegisteredDocument, load_document, load_registry
from .rule_index import semantic_search


_EVENTS = {
    "hail": re.compile(r"\bград(?:а|ом|у|е)?\b", re.IGNORECASE),
    "wear": re.compile(r"\bизнос\w*", re.IGNORECASE),
    "theft": re.compile(r"\b(?:угон|угна|хищ|похищ|краж)\w*", re.IGNORECASE),
}
_EXCLUSION = re.compile(
    r"\b(?:не\s+покрыва\w+|не\s+явля\w+\s+страхов\w+\s+случа\w+"
    r"|(?:исключ[её]н(?:о|а|ы)?|исключа(?:ется|ются))|не\s+возмеща\w*)\b", re.IGNORECASE,
)
_COVERAGE = re.compile(
    r"\b(?:покрыва(?:ется|ются)|входит\s+в\s+покрытие|застрахован\w*\s+от"
    r"|страховым\s+случаем\s+является)\b", re.IGNORECASE,
)
_MIXED_TITLE = re.compile(r"^[^\r\n]+\bи исключения\s*\r?\n", re.IGNORECASE)
_THEFT_DEFINITION = re.compile(r"^хищением\s+призна[её]тся\b", re.IGNORECASE)
_THEFT_SCHEDULE = re.compile(
    r"(?m)^Покрытие и премия\s*\r?\n"
    r"[^\S\r\n]*(?:Ущерб\s+и\s+)?Хищение\s*:\s*[1-9][\d\s]*\s*руб\.",
    re.IGNORECASE,
)
_MONEY = {
    "limit_rub": re.compile(r"\bлимит(?:\s+выплаты)?\s*[:—–-]?\s*(\d[\d\s]*)\s*(?:руб|₽)", re.IGNORECASE),
    "deductible_rub": re.compile(r"\bфраншиза\s*[:—–-]?\s*(\d[\d\s]*)\s*(?:руб|₽)", re.IGNORECASE),
}


def _quote(
    fragment: ClauseFragment, document: Policy, name: str, entry: RegisteredDocument
) -> dict:
    return {
        "quote": fragment.text,
        "source": {
            "document_id": document.document_id,
            "source_file": document.source,
            "registry_id": name,
            "document_kind": entry.kind,
            "edition": entry.edition,
            "source_url": str(entry.source_url) if entry.source_url else document.source_url,
            "page": fragment.source.page_number,
            "clause_number": fragment.source.clause_number,
        },
    }


def _matching_clauses(
    document: Policy, name: str, entry: RegisteredDocument, event: str, overridden: tuple[str, ...]
):
    groups: dict[int, list[ClauseFragment]] = defaultdict(list)
    for index, fragment in enumerate(document.clause_fragments, 1):
        if fragment.source.clause_number not in overridden:
            groups[fragment.section_id or -index].append(fragment)

    theft_schedule = None
    if event == "theft" and entry.kind == "policy":
        for page in document.pages:
            if match := _THEFT_SCHEDULE.search(page.text):
                theft_schedule = ClauseFragment(
                    text=match[0],
                    source=SourceReference(document.document_id, page.page_number, None),
                )
                break

    for fragments in groups.values():
        group_text = "\n".join(fragment.text for fragment in fragments)
        if not _EVENTS[event].search(group_text):
            continue
        other_events = any(rx.search(group_text) for key, rx in _EVENTS.items() if key != event)
        for original in fragments:
            text = original.text
            title = _MIXED_TITLE.match(text) if original.source.clause_number else None
            if title or other_events:
                body = text[title.end():] if title else text
                sentences = (part for part in _SENTENCE_BREAK.split(body) if _EVENTS[event].search(part))
            else:
                sentences = [text]
            for sentence in sentences:
                fragment = original if sentence == text else replace(original, text=sentence)
                defines_covered_theft = theft_schedule is not None and _THEFT_DEFINITION.match(sentence)
                if _EXCLUSION.search(fragment.text):
                    kind = "exclusion"
                elif _COVERAGE.search(fragment.text) or defines_covered_theft:
                    kind = "coverage"
                else:
                    continue

                # Суммы берутся из пункта. При нескольких разных значениях оставляем null.
                money_text = fragment.text if title or other_events else group_text
                amounts = {}
                for key, pattern in _MONEY.items():
                    found = {int("".join(value.split())) for value in pattern.findall(money_text)}
                    amounts[key] = found.pop() if len(found) == 1 else None

                supporting_quotes = [
                    _quote(part, document, name, entry) for part in fragments if part is not original
                ]
                if defines_covered_theft and kind == "coverage":
                    supporting_quotes.append(_quote(theft_schedule, document, name, entry))
                yield {
                    "kind": kind,
                    **_quote(fragment, document, name, entry),
                    **amounts,
                    "supporting_quotes": supporting_quotes,
                }


def prepare_agent_input(
    registry_path: Path, policy_id: str, event_id: str, facts: str, *, index_dir: Path | None = None
) -> dict:
    """Собрать словарь входных данных агента либо указать, чего не хватает."""
    if event_id not in _EVENTS:
        raise ValueError("Допустимые события: hail, wear, theft")
    if not facts.strip():
        raise ValueError("Нужно передать факты события.")

    registry = load_registry(registry_path)
    entry = registry.get(policy_id)
    if entry is None or entry.kind != "policy":
        raise ValueError(f"В реестре нет полиса {policy_id}.")
    if set(entry.overrides) - set(entry.rules):
        raise ValueError("Изменение пункта должно ссылаться на применимые правила.")

    result = {"event_id": event_id, "facts": facts, "clauses": []}
    selected = [(policy_id, entry)]
    for rule_id in dict.fromkeys(entry.rules):
        rules = registry.get(rule_id)
        if rules is None:
            return {
                **result,
                "status": "insufficient_evidence",
                "message": f"В реестре нет применимой редакции правил {rule_id}.",
            }
        if (rules.kind != "rules" or rules.insurer != entry.insurer
                or rules.insurance_type != entry.insurance_type):
            raise ValueError(f"{rule_id}: вид документа, страховщик или вид страхования не совпадает.")
        selected.append((rule_id, rules))

    query = {"hail": "град", "wear": "износ", "theft": "угон"}[event_id]
    clauses = []
    for name, registered in selected:
        try:
            document = load_document(registry_path.parent, registered)
        except PdfInputError as error:
            if registered.kind == "policy":
                raise
            return {
                **result,
                "status": "insufficient_evidence",
                "message": f"Редакция правил {name} недоступна: {error}",
            }
        current = list(_matching_clauses(
            document, name, registered, event_id, entry.overrides.get(name, ())
        ))
        if current and index_dir is not None:
            matches = semantic_search(
                index_dir, f"{query} {facts}", registry_ids=[name], limit=20
            )
            ranks = {
                (item["source"]["page"], item["text"]): rank
                for rank, item in enumerate(matches)
                if item["source"]["document_id"] == document.document_id
            }
            current.sort(key=lambda clause: ranks.get((clause["source"]["page"], clause["quote"]), 20))
        clauses.extend(current)
    if not clauses:
        return {
            **result,
            "status": "insufficient_evidence",
            "message": "В выбранных документах не найдены условия для этого учебного события.",
        }
    return {**result, "status": "ready", "message": None, "clauses": clauses}
