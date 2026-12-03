"""Подбор условий для агента из полиса и явно связанных с ним правил."""

import re
from collections import defaultdict
from dataclasses import replace
from pathlib import Path

from .clause_references import _CLAUSE_HEADING, _SENTENCE_BREAK
from .models import ClauseFragment, Policy, SourceReference
from .pdf_ingestion import PdfInputError
from .registry import RegisteredDocument, load_document, load_registry
from .rule_index import semantic_search
from .semantic_features import HAIL_CONTEXT_PATTERN

_EVENTS = {
    "hail": re.compile(r"\bград(?:а|ом|у|е)?\b", re.IGNORECASE),
    "wear": re.compile(r"\bизнос\w*", re.IGNORECASE),
    "theft": re.compile(r"\b(?:угон|угна|хищ|похищ|краж)\w*", re.IGNORECASE),
}
PILOT_EVENTS = tuple(_EVENTS)
_EXCLUSION = re.compile(
    r"\b(?:не\s+покрыва\w+|не\s+явля\w+\s+страхов\w+\s+случа\w+"
    r"|исключ[её]н(?:о|а|ы)?|исключа(?:ется|ются)|не\s+возмеща\w*)\b", re.IGNORECASE,
)
_COVERAGE = re.compile(
    r"\b(?:покрыва(?:ется|ются)|входит\s+в\s+покрытие|застрахован\w*\s+от"
    r"|страховым\s+случаем\s+является)\b", re.IGNORECASE,
)
_MIXED_TITLE = re.compile(r"^[^\r\n]+\bи исключения\s*\r?\n", re.IGNORECASE)
_THEFT_DEFINITION = re.compile(r"^хищением\s+призна[её]тся\b", re.IGNORECASE)
_THEFT_SCHEDULE = re.compile(
    r"(?m)^Покрытие\s+и\s+премия\s+"
    r"(?:Ущерб\s+и\s+)?Хищение\s*:\s*[1-9][\d\s]*\s*руб\.",
    re.IGNORECASE,
)
_BROAD_COVERAGE = {
    "hail": re.compile(HAIL_CONTEXT_PATTERN, re.IGNORECASE),
}
_DEDUCTIBLE_AMOUNT = r"франшиза(?:\s+составляет)?\s*[:—–-]?\s*(\d[\d\s]*)\s*(?:руб\b|₽)"
_GENERAL_DEDUCTIBLE = re.compile(
    rf"(?:общая\s+|безусловная\s+)?{_DEDUCTIBLE_AMOUNT}\.?\s*$", re.IGNORECASE,
)
_MONEY = {
    "limit_rub": re.compile(r"\bлимит(?:\s+выплаты)?\s*[:—–-]?\s*(\d[\d\s]*)\s*(?:руб|₽)", re.IGNORECASE),
    "deductible_rub": re.compile(rf"\b{_DEDUCTIBLE_AMOUNT}", re.IGNORECASE),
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


def _money_values(pattern: re.Pattern, text: str) -> set[int]:
    return {int("".join(value.split())) for value in pattern.findall(text)}


def _kind(text: str, theft_schedule: ClauseFragment | None) -> str | None:
    if _EXCLUSION.search(text):
        return "exclusion"
    if _COVERAGE.search(text) or (theft_schedule is not None and _THEFT_DEFINITION.match(text)):
        return "coverage"
    return None


def _separate_rules(body: str, theft_schedule: ClauseFragment | None):
    rules: list[tuple[str, str, list[str]]] = []
    for sentence in _SENTENCE_BREAK.split(body):
        if kind := _kind(sentence, theft_schedule):
            rules.append((sentence, kind, []))
        elif rules:
            rules[-1][2].append(sentence)
    return rules


def _matching_clauses(
    document: Policy, source_details: dict, event: str, overridden: tuple[str, ...],
    indexed: frozenset[tuple[int, str]] = frozenset(),
):
    groups: dict[int, list[ClauseFragment]] = defaultdict(list)
    for index, fragment in enumerate(document.clause_fragments, 1):
        if fragment.source.clause_number not in overridden:
            groups[fragment.section_id or -index].append(fragment)

    general_deductibles: dict[int, ClauseFragment] = {}
    for fragments in groups.values():
        if len(fragments) == 1:
            fragment = fragments[0]
            content = _CLAUSE_HEADING.sub("", fragment.text, count=1)
            if match := _GENERAL_DEDUCTIBLE.fullmatch(content):
                general_deductibles[int("".join(match[1].split()))] = fragment

    theft_schedule = None
    if event == "theft" and source_details["document_kind"] == "policy":
        for page in document.pages:
            if match := _THEFT_SCHEDULE.search(page.text):
                theft_schedule = ClauseFragment(
                    text=match[0], source=SourceReference(document.document_id, page.page_number, None),
                )
                break

    for fragments in groups.values():
        group_text = "\n".join(fragment.text for fragment in fragments)
        group_events = {key for key, rx in _EVENTS.items() if rx.search(group_text)}
        for original in fragments:
            body = _CLAUSE_HEADING.sub("", original.text, count=1)
            title = _MIXED_TITLE.match(body) if original.source.clause_number else None
            if title:
                body = body[title.end():]
            rules = _separate_rules(body, theft_schedule)
            split_rules = bool(title or group_events - {event} or len(rules) > 1)
            indexed_fragment = (original.source.page_number, original.text) in indexed
            broad_coverage = _BROAD_COVERAGE.get(event)
            for statement, kind, context in rules:
                events = {key for key, rx in _EVENTS.items() if rx.search(statement)}
                related = event in events or (
                    not events and not split_rules and group_events == {event}
                )
                if not related and not (kind == "exclusion" and not events):
                    if not (indexed_fragment and kind == "coverage" and not events
                            and broad_coverage is not None and broad_coverage.search(statement)):
                        continue

                fragment = replace(original, text=statement) if split_rules else original
                money_text = "\n".join((statement, *context)) if split_rules else group_text
                amounts = {}
                for key, pattern in _MONEY.items():
                    found = _money_values(pattern, money_text)
                    amounts[key] = found.pop() if len(found) == 1 else None
                supporting = [part for part in fragments if part is not original]
                if split_rules:
                    supporting.extend(replace(original, text=sentence) for sentence in context)
                if kind == "coverage" and not _MONEY["deductible_rub"].search(money_text):
                    if len(general_deductibles) == 1:
                        amount, evidence = next(iter(general_deductibles.items()))
                        amounts["deductible_rub"] = amount
                        supporting.append(evidence)
                if kind == "coverage" and theft_schedule is not None and _THEFT_DEFINITION.match(statement):
                    supporting.append(theft_schedule)

                yield {
                    "kind": kind,
                    **_quote(fragment, document, source_details),
                    **amounts,
                    "supporting_quotes": [_quote(part, document, source_details) for part in supporting],
                }


def select_policy_clauses(document: Policy, event_id: str) -> list[dict]:
    """Подобрать условия из загруженного полиса по учебному событию."""
    return list(_matching_clauses(document, {"document_kind": "policy"}, event_id, ()))


def select_registered_clauses(
    root: Path,
    registry: dict[str, RegisteredDocument],
    policy_id: str,
    event_id: str,
    *,
    index_dir: Path | None = None,
    search_context: str = "",
) -> tuple[list[dict], str | None]:
    """Вернуть условия по событию и сообщение, если связанная редакция недоступна."""
    entry = registry.get(policy_id)
    if entry is None or entry.kind != "policy":
        raise ValueError(f"В реестре нет полиса {policy_id}.")
    if set(entry.overrides) - set(entry.rules):
        raise ValueError("Изменение пункта должно ссылаться на применимые правила.")

    selected = [(policy_id, entry)]
    for rule_id in dict.fromkeys(entry.rules):
        rules = registry.get(rule_id)
        if rules is None:
            return [], f"В реестре нет применимой редакции правил {rule_id}."
        if (rules.kind != "rules" or rules.insurer != entry.insurer
                or rules.insurance_type != entry.insurance_type):
            raise ValueError(f"{rule_id}: вид документа, страховщик или вид страхования не совпадает.")
        selected.append((rule_id, rules))

    query = {"hail": "град", "wear": "износ", "theft": "угон"}[event_id]
    clauses = []
    for name, registered in selected:
        try:
            document = load_document(root, registered)
        except PdfInputError as error:
            if registered.kind == "policy":
                raise
            return [], f"Редакция правил {name} недоступна: {error}"
        source_details = {
            "registry_id": name,
            "document_kind": registered.kind,
            "edition": registered.edition,
            "source_url": str(registered.source_url) if registered.source_url else document.source_url,
        }
        ranks = {}
        if index_dir is not None:
            matches = semantic_search(
                index_dir, f"{query} {search_context}", registry_ids=[name], limit=20
            )
            ranks = {
                (item["source"]["page"], item["text"]): rank
                for rank, item in enumerate(matches)
                if item["source"]["document_id"] == document.document_id
            }
        current = list(_matching_clauses(
            document, source_details, event_id, entry.overrides.get(name, ()), frozenset(ranks),
        ))
        if ranks:
            current.sort(key=lambda clause: ranks.get((clause["source"]["page"], clause["quote"]), 20))
        clauses.extend(current)
    return clauses, None


def prepare_agent_input(
    registry_path: Path, policy_id: str, event_id: str, facts: str, *, index_dir: Path | None = None
) -> dict:
    """Собрать словарь входных данных агента либо указать, чего не хватает."""
    if event_id not in _EVENTS:
        raise ValueError("Допустимые события: hail, wear, theft")
    if not facts.strip():
        raise ValueError("Нужно передать факты события.")

    registry = load_registry(registry_path)
    clauses, message = select_registered_clauses(
        registry_path.parent, registry, policy_id, event_id, index_dir=index_dir, search_context=facts
    )
    if not clauses:
        message = message or "В выбранных документах не найдены условия для этого учебного события."
    return {
        "event_id": event_id,
        "facts": facts,
        "clauses": clauses,
        "status": "ready" if clauses else "insufficient_evidence",
        "message": message,
    }
