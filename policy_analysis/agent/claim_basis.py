"""Связать явный выбор в полисе КАСКО с одним определением из проверенных правил."""

import re

from policy_analysis.clause_references import _CLAUSE_HEADING, _SENTENCE_BREAK
from policy_analysis.conditions import PERIOD_LABEL, period_from_text
from policy_analysis.retrieval import _general_terms, _groups, _quote, event_is_stated


_NAME = r'[«"](?P<name>[^«»"]{1,80})[»"]'
_NAMED = re.compile(_NAME)
_SELECTION = re.compile(
    rf"(?P<before>выбран(?:ный)? |включ[её]н )?(?P<kind>страховые риски|(?:страховой )?риск|пакет)"
    rf"(?: страхования)?\s*[:–—-]?\s*{_NAME}(?P<after> (?:выбран|включ[её]н))?(?:\.|$)", re.I,
)
_REFERENCE = re.compile(
    rf"По риску {_NAME} (?:настоящий )?договор заключ[её]н в отношении событий, "
    r"(?:указанных|предусмотренных) в п\.\s*(?P<number>\d+(?:\.\d+)+) Правил(?: страхования)?(?:\.|$)", re.I,
)
_DEFINITION = re.compile(
    rf"(?:(?P<kind>риск|пакет) )?{_NAME}\s*(?:[—–:-]\s*|(?=включает\b|покрывает\b))(?P<body>.+)", re.I,
)
_OPTIONAL = re.compile(
    r"\b(?:не|кроме|исключ\w*|только|может|дополнител\w*|опци\w*|при выборе|если|"
    r"при условии|с согласия|по соглашению|франшиз\w*|лимит\w*)\b", re.I,
)
_EXTRA_CHOICE = re.compile(r"\b(?:опци\w*|доплат\w*|при (?:выборе|подключении)|дополнительн\w* пакет\w*)\b", re.I)
_WITHDRAWN = re.compile(
    r"\b(?:не (?:включ\w*|выбран\w*|применя\w*|действу\w*|заключ\w*|покрыва\w*|входит)|"
    r"отключ\w*|исключ[её]н[аоы]?|в отступление)\b", re.I,
)


def _body(fragment):
    text = fragment.text
    if heading := _CLAUSE_HEADING.match(text):
        text = text[heading.end():]
    return " ".join(text.split())


def _numbered(rules, number):
    # Отдельная отсылка «п. ... настоящих Правил» также может получить номер при чтении PDF.
    # Для определения нужен самостоятельный заголовок без разрыва текста на части.
    matches = [f for f in rules.clause_fragments if f.source.clause_number == number
               and (heading := _CLAUSE_HEADING.match(f.text)) and not heading["labelled"]]
    return matches[0] if len(matches) == 1 and not matches[0].section_id else None


def _definition(rules, name, kind, reference, event):
    """Указанный в полисе подпункт ограничивает выбор даже при более широком заголовке."""
    if reference:
        heading = _numbered(rules, reference.rpartition(".")[0])
        child = _numbered(rules, reference)
        if not heading or not child:
            return []
        definition = _DEFINITION.fullmatch(_body(heading))
        if (not definition or definition["name"].casefold() != name or kind != "риск"
                or (definition["kind"] or kind).casefold() != kind
                or not re.match(r"(?:повреждение|уничтожение|утрата|ущерб|включает)\b", definition["body"], re.I)
                or _OPTIONAL.search(definition["body"])
                or not definition["body"].endswith(":") or "событи" not in definition["body"].casefold()
                or not event_is_stated(event, _SENTENCE_BREAK.split(_body(child), 1)[0])
                or _OPTIONAL.search(_body(child))):
            return []
        return [heading, child]

    matches = [(fragment, match) for fragment in rules.clause_fragments
               if (match := _DEFINITION.fullmatch(_body(fragment))) and match["name"].casefold() == name]
    if len(matches) != 1:
        return []
    fragment, definition = matches[0]
    body = definition["body"]
    statement = _SENTENCE_BREAK.split(body, 1)[0]
    if (fragment.section_id or (definition["kind"] or kind).casefold() != kind
            or not event_is_stated(event, statement) or _OPTIONAL.search(body)
            or "из числа предусмотренных" in body.casefold()
            or not re.search(r"\b(?:включает|входит|покрывает(?:ся)?|повреждение|уничтожение)\b", statement, re.I)):
        return []
    return [fragment]


def _terms(policy, rules, clause):
    """Сохранить общие ограничения, которые обычный отбор добавляет к прямому покрытию."""
    amounts, periods, unresolved = _general_terms(policy, {"document_kind": "policy"}, _groups(policy))
    other_amounts, other_periods, other_unresolved = _general_terms(rules, {"document_kind": "rules"}, _groups(rules))
    amounts = other_amounts | amounts
    periods = other_periods | periods
    support = clause["supporting_quotes"]
    # В одном пункте с событием срок не попадает в общие условия.
    period_hint = None
    for fragment in policy.clause_fragments:
        if not PERIOD_LABEL.search(fragment.text):
            continue
        evidence = _quote(fragment, policy, {"document_kind": "policy"})
        if period := period_from_text(fragment.text):
            periods[period] = evidence
        else:
            unresolved = True
            if re.match(r"(?:срок|период) действия\b", _body(fragment), re.I):
                period_hint = evidence
                break
            period_hint = period_hint or evidence
    if unresolved or other_unresolved or len(periods) > 1:
        clause["period_conflict"] = True
        if period_hint and period_hint["quote"] != clause["quote"] and period_hint not in support:
            support.append(period_hint)
    elif periods:
        period, evidence = next(iter(periods.items()))
        clause["period"] = {"range": period, "evidence": evidence}
        support.append(evidence)
    if len(amounts) == 1:
        (amount, kind), evidence = next(iter(amounts.items()))
        clause["deductible_rub"] = amount
        clause["deductible"] = {"kind": kind, "evidence": evidence}
        support.append(evidence)
    elif amounts:
        clause["deductible_conflict"] = True
    # В таблицах и суммах с расшифровкой прописью обычный разбор может пропустить франшизу.
    for fragment in policy.clause_fragments:
        if (re.search(r"\bфраншиза\b", fragment.text, re.I)
                and not any(fragment.text == evidence["quote"] for evidence in amounts.values())
                and not re.search(r"\bфраншиза\s+не\s+применяется\b", fragment.text, re.I)):
            clause["deductible_conflict"] = True
            support.append(_quote(fragment, policy, {"document_kind": "policy"}))
            break


def selected_basis(policy, rules, event):
    """Без выбора в договоре или единственного применимого определения основания нет."""
    choices = []
    for group in _groups(policy):
        text = _body(group[0])
        selection = _SELECTION.match(text)
        if selection and (selection["before"] or selection["after"] or selection["kind"].casefold() == "страховые риски"):
            choices.append((group, selection, text[selection.end():].strip()))
    if len(choices) != 1:
        return None
    group, selection, tail = choices[0]
    name = selection["name"].casefold()
    reference = _REFERENCE.match(tail)
    if tail and (not reference or reference["name"].casefold() != name):
        return None
    if _EXTRA_CHOICE.search(" ".join(map(_body, group))):
        return None
    for body in map(_body, policy.clause_fragments):
        if re.search(r"\bлимит\b", body, re.I):
            return None
        names = {m["name"].casefold() for m in _NAMED.finditer(body)}
        if (name in names or event_is_stated(event, body)) and (_WITHDRAWN.search(body) or _EXTRA_CHOICE.search(body)):
            return None
    kind = "пакет" if selection["kind"].casefold() == "пакет" else "риск"
    definition = _definition(rules, name, kind, reference["number"] if reference else None, event)
    if not definition:
        return None
    clause = {"kind": "coverage", "limit_rub": None, "deductible_rub": None,
              **_quote(group[0], policy, {"document_kind": "policy"}),
              "supporting_quotes": [_quote(part, policy, {"document_kind": "policy"}) for part in group[1:]]
                                   + [_quote(part, rules, {"document_kind": "rules"}) for part in definition]}
    _terms(policy, rules, clause)
    return clause


def same_definition(clause, basis):
    """Не считать тот же самый текст правил самостоятельным конкурирующим покрытием."""
    return clause["kind"] == "coverage" and any(
        item["source"] == clause["source"] and item["quote"] == clause["quote"]
        for item in basis["supporting_quotes"]
    )


def cite_selected_basis(answer, basis):
    """Сохранить связку и при уточнении, и если срок или франшиза стали главной цитатой."""
    selection = {"quote": basis["quote"], "source": basis["source"]}
    if answer["status"] == "insufficient_evidence":
        citations = answer.setdefault("citations", [])
        citations.append({"role": "basis", **selection})
        citations.extend({"role": "continuation", **item} for item in basis["supporting_quotes"])
    elif verdict := answer.get("verdict"):
        primary = {"quote": verdict["quote"], "source": verdict["source"]}
        if primary in basis["supporting_quotes"] and primary != selection:
            verdict["citations"].append({"role": "continuation", **selection})
