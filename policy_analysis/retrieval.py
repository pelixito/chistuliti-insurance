"""Подбор условий из загруженного полиса."""

import re
from collections import defaultdict
from dataclasses import replace

from .clause_references import _CLAUSE_HEADING, _SENTENCE_BREAK
from .conditions import PERIOD_LABEL, deductible_type, period_from_text
from .models import ClauseFragment, Policy, SourceReference

_EVENTS = {
    "hail": re.compile(r"\bград(?:а|ом|у|е|ин\w*)?\b", re.IGNORECASE),
    "wear": re.compile(r"\bизнос\w*", re.IGNORECASE),
    "theft": re.compile(r"\b(?:угон|угна|украл|хищ|похищ|похитил|краж)\w*", re.IGNORECASE),
    "accident": re.compile(
        r"\b(?:дтп|дорожно[-\s]транспортн\w+\s+происшеств\w*|авари(?:я|и|ю|ей|й)"
        r"|столкновени\w*|столкнул\w*|врезал\w*|въехал\w*\s+в)\b", re.I,
    ),
    "fallen_tree": re.compile(
        r"\b(?:падени\w*\s+(?:дерев\w*|ветк\w*|ветв\w*)|дерев\w*\s+(?:упал|рухнул)\w*"
        r"|(?:упал|рухнул)\w*\s+(?:дерев\w*|ветк\w*|ветв\w*))\b", re.I,
    ),
    "parking": re.compile(r"\b(?:на\s+(?:парковк|стоянк)|во\s+время\s+стоянк)\w*", re.I),
    "vandalism": re.compile(
        r"\b(?:вандал\w*|хулиган\w*|(?:противоправн|умышленн)\w+\s+действи\w+\s+третьих\s+лиц|пдтл)\b", re.I,
    ),
    "fire": re.compile(r"\b(?:пожар(?:а|е|ом|ы|ов)?|возгоран\w*|загорел\w*|сгорел\w*|поджог\w*)\b", re.I),
    "flood": re.compile(r"\b(?:затоп\w*|подтоп\w*|наводнени\w*|павод\w*|залив\s+водой)\b", re.I),
    "glass": re.compile(r"\b(?:ст[её]к(?:л[аоуе]|лом|лами|ол)|остеклени\w*|лобовух\w*)\b", re.I),
    "animal": re.compile(r"\b(?:животн\w+|лос[ьяею]\w*|олен[ьяею]\w*|кабан\w*|собак\w*)\b", re.I),
    "unknown_party": re.compile(
        r"\b(?:(?:неустановленн|неизвестн)\w*\s+(?:лиц|водител|человек)\w*"
        r"|неизвестные|кто-то|виновник\s+(?:скрылся|неизвестен|не\s+установлен))\b", re.I,
    ),
}
SUPPORTED_EVENTS = tuple(_EVENTS)
_EXCLUSION = re.compile(
    r"\b(?:не\s+покрыва\w+|не\s+явля\w+\s+страхов\w+\s+случа\w+"
    r"|освобожда\w*\s+от\s+(?:страхов\w+\s+)?выплат\w*|отказывает\s+в\s+выплате"
    r"|исключ[её]н(?:о|а|ы)?|исключа(?:ется|ются)|не\s+возмеща\w*"
    r"|не\s+(?:выплачива\w+|производ\w+)\s+(?:страхов\w+\s+)?(?:выплат\w*|возмещени\w*))\b",
    re.IGNORECASE,
)
_COVERAGE = re.compile(
    r"\b(?:покрыва(?:ется|ются)|входит\s+в\s+покрытие|застрахован\w*\s+от"
    r"|страховым\s+случаем\s+является|покрываемые\s+риски\s*(?=:))\b", re.IGNORECASE,
)
_MIXED_TITLE = re.compile(r"^[^\r\n]+\bи исключения\s*\r?\n", re.IGNORECASE)
_THEFT_DEFINITION = re.compile(r"^хищением\s+призна[её]тся\b", re.IGNORECASE)
_THEFT_SCHEDULE = re.compile(
    r"(?m)^Покрытие\s+и\s+премия\s+"
    r"(?:Ущерб\s+и\s+)?Хищение\s*:\s*[1-9][\d\s]*\s*руб\.",
    re.IGNORECASE,
)
_DEDUCTIBLE_AMOUNT = r"франшиза(?:\s+составляет)?\s*[:—–-]?\s*(\d[\d\s]*)\s*(?:руб\b|₽)"
_GENERAL_DEDUCTIBLE = re.compile(
    rf"(?:(?:общая|безусловная|условная)\s+)*{_DEDUCTIBLE_AMOUNT}\.?\s*$", re.IGNORECASE,
)
_NO_DEDUCTIBLE = re.compile(r"\b(?:без\s+франшизы|франшиза\s+не\s+применяется)\b", re.IGNORECASE)
_MONEY = {
    "limit_rub": re.compile(r"\bлимит(?:\s+выплаты)?\s*[:—–-]?\s*(\d[\d\s]*)\s*(?:руб|₽)", re.IGNORECASE),
    "deductible_rub": re.compile(rf"\b{_DEDUCTIBLE_AMOUNT}", re.IGNORECASE),
}


_EVENT_NEGATION = re.compile(r"\b(?:не(?:\s+было)?|без|возможно|вероятно)\s+$", re.IGNORECASE)
_ABSENT_EVENT = re.compile(r"^\s+(?:и\s+дополнительных\s+опций\s+)?(?:нет|не\s+было|не\s+произошло)\b", re.I)


def user_statements(facts):
    return re.sub(r"(?m)^Уточнение\. Вопрос: [^\n]*\nОтвет пользователя: ", "", facts)


def event_is_stated(event_id, facts):
    facts = user_statements(facts)
    pattern = _EVENTS.get(event_id)
    return bool(pattern and any(
        not _EVENT_NEGATION.search(facts[max(0, match.start() - 24):match.start()])
        and not _ABSENT_EVENT.match(facts[match.end():])
        and not re.match(r"\s+ли\b", facts[match.end():], re.I)
        for match in pattern.finditer(facts)
    ))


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


def _groups(document):
    groups: dict[int, list[ClauseFragment]] = defaultdict(list)
    for index, fragment in enumerate(document.clause_fragments, 1):
        groups[fragment.section_id or -index].append(fragment)
    return groups.values()


def _general_terms(document, source_details, groups):
    general_deductibles: dict[tuple[int, str | None], dict] = {}
    general_periods: dict[tuple[str, str, bool], dict] = {}
    unresolved_period = False
    for fragments in groups:
        text = "\n".join(fragment.text for fragment in fragments)
        mentions_period = PERIOD_LABEL.search(text)
        if mentions_period and not any(rx.search(text) for rx in _EVENTS.values()):
            if period := period_from_text(text):
                evidence = next((part for part in fragments if period_from_text(part.text) == period), fragments[0])
                general_periods[period] = _quote(evidence, document, source_details)
            else:
                unresolved_period = True
        if len(fragments) == 1:
            fragment = fragments[0]
            content = _CLAUSE_HEADING.sub("", fragment.text, count=1)
            if match := _GENERAL_DEDUCTIBLE.fullmatch(content):
                general_deductibles[(int("".join(match[1].split())), deductible_type(content))] = _quote(fragment, document, source_details)

    return general_deductibles, general_periods, unresolved_period


def _matching_clauses(document, source_details, event, linked_rules, exclusion_events):
    groups = _groups(document)
    general_deductibles, general_periods, unresolved_period = _general_terms(document, source_details, groups)
    if linked_rules is not None:
        deductibles, periods, unresolved = _general_terms(
            linked_rules, {"document_kind": "rules"}, _groups(linked_rules),
        )
        general_deductibles = deductibles | general_deductibles
        general_periods = periods | general_periods
        unresolved_period |= unresolved

    theft_schedule = None
    if event == "theft" and source_details["document_kind"] == "policy":
        for page in document.pages:
            if match := _THEFT_SCHEDULE.search(page.text):
                theft_schedule = ClauseFragment(
                    text=match[0], source=SourceReference(document.document_id, page.page_number, None),
                )
                break

    for fragments in groups:
        group_text = "\n".join(fragment.text for fragment in fragments)
        group_events = {key for key, rx in _EVENTS.items() if rx.search(group_text)}
        for original in fragments:
            body = _CLAUSE_HEADING.sub("", original.text, count=1)
            title = _MIXED_TITLE.match(body) if original.source.clause_number else None
            if title:
                body = body[title.end():]
            rules = _separate_rules(body, theft_schedule)
            split_rules = bool(title or group_events - {event} or len(rules) > 1)
            for statement, kind, context in rules:
                events = {key for key, rx in _EVENTS.items() if rx.search(statement)}
                related = event in events or (
                    not events and not split_rules and group_events == {event}
                )
                if not related and not (kind == "exclusion" and (not events or events & exclusion_events)):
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
                terms = {}
                linked_quotes = []
                if kind == "coverage":
                    period = period_from_text(money_text)
                    if period and not unresolved_period and not (general_periods.keys() - {period}):
                        period_sources = [fragment, *supporting]
                        evidence = next((part for part in period_sources if period_from_text(part.text) == period), fragment)
                        terms["period"] = {"range": period, "evidence": _quote(evidence, document, source_details)}
                    elif not PERIOD_LABEL.search(money_text) and not unresolved_period and len(general_periods) == 1:
                        period, evidence = next(iter(general_periods.items()))
                        terms["period"] = {"range": period, "evidence": evidence}
                        linked_quotes.append(evidence)
                    elif general_periods or unresolved_period or PERIOD_LABEL.search(money_text):
                        terms["period_conflict"] = True
                    if amounts["deductible_rub"] is not None:
                        if linked_rules is not None and any(key != (amounts["deductible_rub"], deductible_type(money_text)) for key in general_deductibles):
                            terms["deductible_conflict"] = True
                        evidence = next((part for part in (fragment, *supporting)
                                         if _MONEY["deductible_rub"].search(part.text)), fragment)
                        terms["deductible"] = {"kind": deductible_type(money_text),
                                               "evidence": _quote(evidence, document, source_details)}
                if kind == "coverage" and _NO_DEDUCTIBLE.search(money_text):
                    if amounts["deductible_rub"] is not None:
                        terms["deductible_conflict"] = True
                elif kind == "coverage" and not _MONEY["deductible_rub"].search(money_text):
                    if len(general_deductibles) == 1:
                        (amount, deductible_kind), evidence = next(iter(general_deductibles.items()))
                        amounts["deductible_rub"] = amount
                        terms["deductible"] = {"kind": deductible_kind,
                                               "evidence": evidence}
                        linked_quotes.append(evidence)
                    elif general_deductibles:
                        terms["deductible_conflict"] = True
                elif kind == "coverage" and amounts["deductible_rub"] is None:
                    terms["deductible_conflict"] = True
                if kind == "coverage" and theft_schedule is not None and _THEFT_DEFINITION.match(statement):
                    supporting.append(theft_schedule)

                yield {
                    "kind": kind,
                    **_quote(fragment, document, source_details),
                    **amounts,
                    **terms,
                    "supporting_quotes": [_quote(part, document, source_details) for part in supporting] + linked_quotes,
                }


def select_policy_clauses(
    document: Policy, event_id: str, *, document_kind: str = "policy",
    linked_rules: Policy | None = None, facts: str = "",
) -> list[dict]:
    """Проверять и частные исключения, например для стекла при падении дерева."""
    statements = user_statements(facts)
    exclusion_events = {key for key, pattern in _EVENTS.items() if pattern.search(statements)}
    return list(_matching_clauses(
        document, {"document_kind": document_kind}, event_id, linked_rules, exclusion_events,
    ))
