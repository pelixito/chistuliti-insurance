"""Сверка явно выбранного события с диапазоном по умолчанию в привязанных правилах."""

import re

from policy_analysis.retrieval import _quote
from .claim_basis import _REFERENCE, _SELECTION, _body, _definition, _numbered
from .review import verify_profile_rows


_DEFAULT = re.compile(
    r'если договором страхования (?:прямо )?не предусмотрено иное, договор страхования '
    r'по риску [«"](?P<name>[^»"]{1,80})[»"] считается заключ[её]нным в отношении событий, '
    r'предусмотренных п\.\s*п\.\s*(?P<start>\d+(?:\.\d+)+)\s*[-–—]\s*'
    r'(?P<end>\d+(?:\.\d+)+) настоящих правил\b', re.I,
)
_CHANGE = re.compile(
    r'особые условия|в отступление|стороны согласовали|дополнительно включ|'
    r'дополнительн\w* (?:покрыти|риск)|расширен\w* покрыти|также (?:включ|покрыва)|'
    r'изменени\w* перечня|в дополнение к|стихийн|иные риски|доплат\w*|'
    r'включ\w* дополнительно|также распространяется|расширя\w* перечень', re.I,
)
_HAIL = re.compile(r'\bград(?:а|ом)?\b', re.I)


def reviewed_hail_gap(policy, rules, model):
    gap = default_range_gap(policy, rules)
    if not gap:
        return None
    quotes = [{"kind": c["source"]["document_kind"], "page": c["source"]["page"],
               "clause_number": c["source"]["clause_number"], "text": c["quote"]} for c in gap["citations"]]
    selection = quotes[0]["clause_number"]
    context = [{"kind": "policy", "page": f.source.page_number, "clause_number": selection, "text": f.text}
               for f in policy.clause_fragments if f.source.clause_number == selection]
    if not selection or sum(len(row["text"]) for row in context) > 4000:
        return None
    draft = [{"id": "R1", "label": gap["label"], "value": gap["value"], "quotes": quotes}]
    if "R1" in verify_profile_rows(model, draft, passages=context + quotes[1:]):
        return {"status": "answered", "verdict": None, "message": gap["value"], "citations": gap["citations"]}
    return None


def default_range_gap(policy, rules):
    """Только явный выбор ДТП в сравнении с отдельно определённым стихийным явлением."""
    choices = []
    for fragment in policy.clause_fragments:
        text = _body(fragment)
        if _CHANGE.search(text) or _HAIL.search(text):
            return None
        if selection := _SELECTION.match(text):
            choices.append((fragment, selection, text[selection.end():].strip()))
    if len(choices) != 1:
        return None
    choice, selection, tail = choices[0]
    reference = _REFERENCE.match(tail)
    name = selection["name"].casefold()
    if (not reference or reference["name"].casefold() != name
            or selection["kind"].casefold() != "страховые риски"):
        return None
    number = reference["number"]
    parent, _, selected = number.rpartition(".")
    # Не смешиваем дополнительные или противоречащие ссылки с единственным выбором.
    siblings = re.compile(r"(?<!\d)" + re.escape(parent) + r"\.\d+\b")
    for fragment in policy.clause_fragments:
        if any(n != number for n in siblings.findall(fragment.text)):
            return None
    definition = _definition(rules, name, "риск", number, "accident")
    if not definition or not re.match(r"(?:дорожно-транспортн|ДТП\b)", _body(definition[1]), re.I):
        return None
    defaults = [(f, m) for f in rules.clause_fragments
                for m in _DEFAULT.finditer(" ".join(f.text.split())) if m["name"].casefold() == name]
    if len(defaults) != 1:
        return None
    default, match = defaults[0]
    normalized = " ".join(default.text.split())
    if normalized[:match.start()].strip() and not re.search(
        r"(?m)^\s*если договором страхования ", default.text, re.I
    ):
        return None
    left, _, first = match["start"].rpartition(".")
    right, _, last = match["end"].rpartition(".")
    if (left != parent or right != parent or max(map(len, (first, last, selected))) > 4
            or not int(first) <= int(selected) <= int(last)
            or not 1 <= int(last) - int(first) <= 30):
        return None
    tail = normalized[match.end():].strip()
    if tail not in ("", "."):
        optional = re.fullmatch(
            r'\(события, предусмотренные в п\.\s*п\.\s*' + re.escape(parent) +
            r'\.(\d{1,4})\s*[-–—]\s*' + re.escape(parent) +
            r'\.(\d{1,4}) являются застрахованными по риску [«"]' + re.escape(name) +
            r'[»"] только в случае, если это прямо предусмотрено договором страхования\)\.?', tail, re.I,
        )
        if not optional or not int(last) < int(optional[1]) <= int(optional[2]):
            return None
    examples = []
    for i in range(int(first), int(last) + 1):
        clause = _numbered(rules, f"{parent}.{i}")
        if not clause:
            return None
        if _HAIL.search(clause.text):
            if (i == int(selected) or not re.match(r"(?:необычных для данной местности )?стихийных явлений\b",
                                                   _body(clause), re.I)
                    or re.search(r"\b(?:не|кроме|исключ\w*|только|при|опци\w*|доплат\w*|плат\w*|если)\b",
                                 clause.text, re.I)):
                return None
            examples.append(clause)
    if len(examples) != 1:
        return None
    example, = examples
    # Цитируем предложение выбора, не отрывая номер от названия риска.
    raw = re.search(r'По\s+риску\s+[^.!?]+?в\s+п\.\s*' + re.escape(number)
                    + r'\s+Правил(?:\s+страхования)?\.?', choice.text, re.I)
    if not raw or len(name) > 50 or any(len(f.text) > 1024 for f in (default, definition[1], example)):
        return None
    citations = [{"role": "basis", **_quote(choice, policy, {"document_kind": "policy"}), "quote": raw[0]}]
    citations.extend({"role": "basis", **_quote(f, rules, {"document_kind": "rules"})}
                     for f in (default, definition[1], example))
    return {
        "label": "Пробел покрытия",
        "value": (f"По риску «{selection['name']}» правила по умолчанию включают пункт о стихийных явлениях, "
                  "в том числе о граде. Полис указывает только пункт о ДТП. Защита от града по этому выбору "
                  "не подтверждена. Уточните у страховщика, можно ли добавить покрытие стихийных явлений."),
        "citations": citations,
    }
