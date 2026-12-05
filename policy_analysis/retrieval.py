"""Подбор условий из загруженного полиса."""

import re
from collections import defaultdict
from dataclasses import replace

from .clause_references import _CLAUSE_HEADING, _SENTENCE_BREAK
from .conditions import GLOBAL_PERIOD_LABEL, PERIOD_LABEL, deductible_type, period_from_text
from .models import ClauseFragment, Policy, SourceReference

_EVENTS = {
    "accident": re.compile(r"\b(?:дтп|дорожно[-\s]+транспортн\w+\s+происшеств\w*"
                           r"|столкновени\w*|наезд\w*)\b", re.IGNORECASE),
    "hail": re.compile(r"\bград(?:а|ом|у|е)?\b", re.IGNORECASE),
    "wear": re.compile(r"\bизнос\w*", re.IGNORECASE),
    "theft": re.compile(r"\b(?:угон|угна|хищ|похищ|краж)\w*", re.IGNORECASE),
}
# Износ остаётся признаком исключения при подборе фрагментов полиса.
SUPPORTED_EVENTS = ("theft", "accident", "hail")
_EXCLUSION = re.compile(
    r"\b(?:не\s+покрыва\w+|не\s+явля\w+\s+страхов\w+\s+случа\w+"
    r"|исключ[её]н(?:о|а|ы)?|исключа(?:ется|ются)|не\s+возмеща\w*"
    r"|не\s+(?:выплачива\w+|производ\w+)\s+(?:страхов\w+\s+)?(?:выплат\w*|возмещени\w*))\b",
    re.IGNORECASE,
)
_COVERAGE = re.compile(
    r"\b(?:покрыва(?:ется|ются)|входит\s+в\s+покрытие|застрахован\w*\s+от"
    r"|страховым\s+случаем\s+является|покрываемые\s+риски\s*(?=:))\b", re.IGNORECASE,
)
_ALL_RISKS = re.compile(
    r"(?<!не )\b(?:для\s+всех\s+(?:страховых\s+)?рисков|по\s+всем\s+(?:страховым\s+)?рискам)\b",
    re.IGNORECASE,
)
_CONTRACT_PERIOD_LABEL = re.compile(
    r"\b(?:(?:договор|полис|страхование)\s+действует|"
    r"(?:срок|период)\s+действия\s+(?:договора|полиса|страхования))\b", re.IGNORECASE,
)
_MIXED_TITLE = re.compile(r"^[^\r\n]+\bи исключения\s*\r?\n", re.IGNORECASE)
_THEFT_DEFINITION = re.compile(r"^хищением\s+призна[её]тся\b", re.IGNORECASE)
_THEFT_SCHEDULE = re.compile(
    r"(?m)^Покрытие\s+и\s+премия\s+"
    r"(?:Ущерб\s+и\s+)?Хищение\s*:\s*[1-9][\d\s]*\s*руб\.",
    re.IGNORECASE,
)
_DEDUCTIBLE_AMOUNT = r"франшиза(?:\s+(?:составляет|в\s+размере))?\s*[:—–-]?\s*(\d[\d\s]*)\s*(?:руб(?:л(?:ь|я|ей))?\b|₽)"
_GENERAL_DEDUCTIBLE = re.compile(
    rf"(?:(?:общая|безусловная|условная)\s+)*{_DEDUCTIBLE_AMOUNT}\.?\s*$", re.IGNORECASE,
)
_NO_DEDUCTIBLE = re.compile(r"\b(?:без\s+франшизы|франшиза\s+не\s+применяется)\b", re.IGNORECASE)
_GENERAL_NO_DEDUCTIBLE = re.compile(rf"(?:общая\s+)?{_NO_DEDUCTIBLE.pattern}\.?\s*$", re.IGNORECASE)
_MONEY = {
    "limit_rub": re.compile(r"\bлимит(?:\s+выплаты)?\s*[:—–-]?\s*(\d[\d\s]*)\s*(?:руб|₽)", re.IGNORECASE),
    "deductible_rub": re.compile(rf"\b{_DEDUCTIBLE_AMOUNT}", re.IGNORECASE),
}

_RULE_OVERRIDE = re.compile(
    r"\bпункт\s+(?P<number>[1-9]\d*(?:\.\d+)*)\s+правил(?:\s+страхования)?"
    r"\s+не\s+применяется(?:\s+к\s+настоящему\s+договору)?\s*(?=[.;!]|$)", re.IGNORECASE,
)
_DIRECT_NEGATION = re.compile(r"\bне\s+(?=покрыва(?:ется|ются)\b)", re.IGNORECASE)


def rule_overrides(policy: Policy) -> dict[str, ClauseFragment]:
    return {match["number"]: fragment for fragment in policy.clause_fragments
            for match in _RULE_OVERRIDE.finditer(fragment.text)}


def excluded_rule(number: str | None, overrides: dict) -> str | None:
    if number is not None:
        return next((root for root in overrides if number == root or number.startswith(root + ".")), None)
    return None


def _clause_statement(clause: dict) -> str:
    statement = _CLAUSE_HEADING.sub("", clause["quote"], count=1)
    return " ".join(_DIRECT_NEGATION.sub("", statement, count=1).casefold().split()).rstrip(".")


def apply_policy_precedence(policy: Policy, individual: list[dict], public: list[dict]) -> list[dict]:
    """Исключить явно заменённые пункты и оставить источник изменения в результате."""
    overrides = rule_overrides(policy)
    criteria = {(_clause_statement(item), item["kind"]) for item in individual}
    evidence = {}
    applicable = []
    for rule in public:
        number = excluded_rule(rule["source"]["clause_number"], overrides)
        if number is not None:
            evidence[number] = _quote(overrides[number], policy, {"document_kind": "policy"})
            continue
        opposite = "exclusion" if rule["kind"] == "coverage" else "coverage"
        if (_clause_statement(rule), opposite) not in criteria:
            applicable.append(rule)
    if evidence:
        individual = [{**item, "supporting_quotes": [*item["supporting_quotes"], *evidence.values()]}
                      for item in individual]
    return individual + applicable


def _quote(fragment: ClauseFragment, document: Policy, source_details: dict) -> dict:
    return {
        "quote": fragment.text,
        "source": {
            "document_id": document.document_id,
            "source_file": document.source,
            **({"pdf_url": document.source_url} if document.source_url else {}),
            **source_details,
            "page": fragment.source.page_number,
            "clause_number": fragment.source.clause_number,
        },
    }


def _general_deductibles(document: Policy, source_details: dict, overrides: dict) -> dict:
    deductibles = {}
    for fragment in document.clause_fragments:
        if fragment.section_id is not None or excluded_rule(fragment.source.clause_number, overrides) is not None:
            continue
        content = _CLAUSE_HEADING.sub("", fragment.text, count=1)
        if match := _GENERAL_DEDUCTIBLE.fullmatch(content):
            term = (int("".join(match[1].split())), deductible_type(content))
        elif _GENERAL_NO_DEDUCTIBLE.fullmatch(content):
            term = (0, None)
        else:
            continue
        deductibles[term] = _quote(fragment, document, source_details)
    return deductibles


def _general_period_texts(text: str):
    if not any(pattern.search(text) for pattern in _EVENTS.values()) or GLOBAL_PERIOD_LABEL.search(text):
        if PERIOD_LABEL.search(text):
            yield text
    else:
        for sentence in _SENTENCE_BREAK.split(text):
            if _CONTRACT_PERIOD_LABEL.search(sentence) and not any(pattern.search(sentence) for pattern in _EVENTS.values()):
                yield sentence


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
    document: Policy, source_details: dict, event: str, *, fallback_deductibles=None, check_period=True,
):
    groups: dict[int, list[ClauseFragment]] = defaultdict(list)
    for index, fragment in enumerate(document.clause_fragments, 1):
        groups[fragment.section_id or -index].append(fragment)

    general_deductibles = _general_deductibles(document, source_details, {}) or fallback_deductibles or {}
    general_periods: dict[tuple[str, str, bool], list[ClauseFragment]] = {}
    unresolved_period = False
    if check_period:
        for fragments in groups.values():
            text = "\n".join(fragment.text for fragment in fragments)
            for candidate in _general_period_texts(text):
                if period := period_from_text(candidate):
                    general_periods[period] = fragments
                else:
                    unresolved_period = True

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
            for statement, kind, context in rules:
                events = {key for key, rx in _EVENTS.items() if rx.search(statement)}
                related = event in events or (
                    not events and not split_rules and group_events == {event}
                )
                if not related and not (kind == "exclusion" and (not events or _ALL_RISKS.search(statement))):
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
                if kind == "coverage" and check_period:
                    if period := period_from_text(money_text):
                        period_sources = [fragment, *supporting]
                    elif not PERIOD_LABEL.search(money_text) and not unresolved_period and len(general_periods) == 1:
                        period, period_sources = next(iter(general_periods.items()))
                    else:
                        period_sources = []
                    if period:
                        evidence = next((part for part in period_sources if period_from_text(part.text) == period),
                                        period_sources[0])
                        terms["period"] = {"range": period, "evidence": _quote(evidence, document, source_details)}
                        supporting.extend(part for part in period_sources if part != fragment and part not in supporting)
                    elif general_periods or unresolved_period or PERIOD_LABEL.search(money_text):
                        terms["period_conflict"] = True
                if kind == "coverage" and amounts["deductible_rub"] is not None:
                    evidence = next((part for part in (fragment, *supporting)
                                     if _MONEY["deductible_rub"].search(part.text)), fragment)
                    terms["deductible"] = {"kind": deductible_type(money_text),
                                           "evidence": _quote(evidence, document, source_details)}
                supporting_quotes = [_quote(part, document, source_details) for part in supporting]
                if kind == "coverage" and _NO_DEDUCTIBLE.search(money_text):
                    if amounts["deductible_rub"] is not None:
                        terms["deductible_conflict"] = True
                elif kind == "coverage" and not _MONEY["deductible_rub"].search(money_text):
                    if len(general_deductibles) == 1:
                        (amount, deductible_kind), evidence = next(iter(general_deductibles.items()))
                        amounts["deductible_rub"] = amount
                        terms["deductible"] = {"kind": deductible_kind, "evidence": evidence}
                        supporting_quotes.append(evidence)
                    elif general_deductibles:
                        terms["deductible_conflict"] = True
                elif kind == "coverage" and amounts["deductible_rub"] is None:
                    terms["deductible_conflict"] = True
                if kind == "coverage" and theft_schedule is not None and _THEFT_DEFINITION.match(statement):
                    supporting_quotes.append(_quote(theft_schedule, document, source_details))

                yield {
                    "kind": kind,
                    **_quote(fragment, document, source_details),
                    **amounts,
                    **terms,
                    "supporting_quotes": supporting_quotes,
                }


def select_policy_clauses(
    document: Policy, event_id: str, *, document_kind: str = "policy", rules: Policy | None = None, check_period=True,
) -> list[dict]:
    """Подобрать условия из загруженного полиса по учебному событию."""
    source_details = {"document_kind": document_kind}
    if rules is None:
        return list(_matching_clauses(document, source_details, event_id, check_period=check_period))
    rules_source = {"document_kind": "rules"}
    fallback = _general_deductibles(rules, rules_source, rule_overrides(document))
    individual = list(_matching_clauses(document, source_details, event_id,
                                       fallback_deductibles=fallback, check_period=check_period))
    public = list(_matching_clauses(rules, rules_source, event_id, check_period=check_period))
    return apply_policy_precedence(document, individual, public)
