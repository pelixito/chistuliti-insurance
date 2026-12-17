"""Узкие проверки явно записанных ограничений КАСКО до проверки смысла моделью."""

import re
from dataclasses import replace

from policy_analysis.retrieval import _quote, user_statements


PARTICIPANTS = "Сколько участников было в этом ДТП по документам о происшествии?"
LOCATION = "Событие произошло на подъезде к платному участку, на съезде с него или вне этих участков?"
_TURN = re.compile(r"(?m)^Уточнение\. Вопрос: (.+)\nОтвет пользователя: (.+)$")
_UNCERTAIN = re.compile(
    r"\b(?:если|возможно|наверное|вероятно|предположительно|не уверен\w*|кажется|допустим|"
    r"пример\w*|думаю|предполагаю|не установлено|неизвестно|сомневаюсь|не знаю|может быть)\b", re.I,
)
_HEADING = re.compile(r"^(?:\d+(?:\.\d+)*\.\s*)?Не являются страховыми (?:рисками и страховыми )?случаями\s*:", re.I)
_DIRECT = re.compile(r"(?:\d+(?:\.\d+)*\.\s*)?ДТП с одним участником не покрывается\.?", re.I)
_OVERRIDE = re.compile(
    r"\b(?:исключени\w* не применя\w*|все ДТП покрыва\w*|отменя\w* исключени\w*|"
    r"распространяется на все ДТП|в отступление от (?:пункта|п\.))", re.I,
)
_SINGLE = re.compile(
    r"(?:^|(?<=[;:\n]))\s*((?:[а-я]\)\s*)?(?:убыток в результате )?ДТП с одним участником)(?=[;.]|$)", re.I,
)
_EXPLICIT_ONE = re.compile(
    r"(?:произошло |было )?ДТП с одним участником|"
    r"(?:в ДТП |у ДТП )?(?:был |был только )?один участник(?: ДТП)?|"
    r"я (?:был |была )?единственный участник ДТП", re.I,
)
_MORE = re.compile(
    r"\b(?:не один|не был\w* единственн\w*|(?:[2-9]|два|двое|три|несколько) (?:участник|автомобил|машин)\w*|"
    r"друг\w* (?:машин|автомобил|водител|участник)\w*|второ[йг]\w*)\b", re.I,
)
_LIMIT = re.compile(
    r"Событие может быть признано страховым случаем только если оно произошло в период "
    r"нахождения ТС в пределах Территории\s+страхования(?: в течение срока действия Полиса(?: \(Договора\))?)?\.",
    re.I,
)
_REGION = re.compile(r"^\d+(?:\.\d+)*\.\s*Территория страхования\s*[-–—:]+\s*-?\s*платные участки", re.I)
_ROADS = re.compile(r"подъездные участки и участки съезда с платного участка автомобильной дороги\.", re.I)
_OUTSIDE = re.compile(
    r"(?:[^,?!]{1,120}, (?=парковка|столкновение|ДТП|событие))?"
    r"(?:(?:ДТП|событие|столкновение) (?:было |произошло )?|парковка (?:во дворе, )?)?"
    r"вне (?:платного участка(?:, подъезда и съезда)?|территории страхования)", re.I,
)
_INSIDE = re.compile(
    r"\b(?:на (?:застрахованном|платном|включ[её]нном|подъездном) участке|"
    r"на (?:подъезде|съезде|участке съезда|платной (?:трассе|дороге))|"
    r"в пределах территории|на территории страхования|входит в территорию)\b", re.I,
)
_CORRECTION = re.compile(
    r"\b(?:ошиб\w*|перепутал\w*|поправ\w*|исправля\w*|на самом деле|неверно|не так|"
    r"вс[её]-таки|опроверг\w*|неправда|не помню|могу ошибаться)\b", re.I,
)
_OTHER_AREA = re.compile(
    r"\b(?:в отступление|особые условия|парков\w*|двор\w*|стоянк\w*|расшир\w*[^.;]{0,80}территори\w*|"
    r"территория (?:страхования|покрытия) (?:[-–—:] ?)+(?!платные участки|[-–— ])\w+|"
    r"территори\w*[^.;]{0,80}(?:расшир\w*|дополн\w*|не применя\w*|отмен\w*|также|входят))\b", re.I,
)


def _source(policy, fragment, text=None):
    if text is not None:
        fragment = replace(fragment, text=text)
    return _quote(fragment, policy, {"document_kind": "policy"})


def _condition(primary, support, reason, evidence, question=None):
    # Это только предложение для проверки. Статус confirmed всё равно проверит второй вызов.
    return {"kind": "exclusion", **primary, "supporting_quotes": support, "limit_rub": None,
            "deductible_rub": None, "condition_assessment": {
                "status": "confirmed" if evidence else "unknown", "fact": reason,
                "evidence": evidence, "question": question,
            }}


def _statement(pattern, text):
    return next((part.strip() for part in re.split(r"(?<=[.!?;])\s+|\n+", text)
                 if pattern.fullmatch(part.strip().rstrip(".!;"))), None)


def _single_participant(policy, clauses, facts):
    entries = []
    for fragment in policy.clause_fragments:
        header = _HEADING.search(fragment.text)
        if header and (match := _SINGLE.search(fragment.text, header.end())):
            entries.append((fragment, header[0], match[1]))
        elif _DIRECT.fullmatch(fragment.text):
            entries.append((fragment, None, fragment.text))
    if len(entries) != 1:
        return None
    fragment, header, item = entries[0]
    # Не дать оценке длинного перечня решить исход вместо проверки его конкретного подпункта.
    for clause in clauses:
        if clause["source"]["document_kind"] == "policy" and item in clause["quote"]:
            clause["mixed_conditions"] = True
    if any(_OVERRIDE.search(f.text) or (f is not fragment and "с одним участником" in f.text.casefold())
           for f in policy.clause_fragments):
        return None
    statements = user_statements(facts)
    evidence = _statement(_EXPLICIT_ONE, statements)
    answers = [a for q, a in _TURN.findall(facts) if q == PARTICIPANTS]
    if answers:
        evidence = answers[0] if re.fullmatch(r"(?:один|1)(?: участник)?[.!]?", answers[0], re.I) else None
    if _UNCERTAIN.search(statements) or _MORE.search(statements) or _CORRECTION.search(statements) or len(answers) > 1:
        evidence = None
    if evidence:
        reason = "В ДТП был один участник. По полису ущерб от такого ДТП исключён."
    else:
        reason = "Полис исключает ДТП с одним участником. Число участников пока не подтверждено."
    support = [_source(policy, fragment, header)] if header else []
    question = None if evidence or answers or _MORE.search(statements) else PARTICIPANTS
    return _condition(_source(policy, fragment, item), support, reason, evidence, question)


def _territory(policy, facts):
    statements = user_statements(facts)
    evidence = _statement(_OUTSIDE, statements)
    if (not evidence or _UNCERTAIN.search(statements) or _INSIDE.search(statements) or _CORRECTION.search(statements)
            or re.search(r"\b(?:не|нет|ни|ли|якобы)\b", evidence, re.I)):
        return None
    fragments = policy.clause_fragments
    limits = [(f, m[0]) for f in fragments if (m := _LIMIT.search(f.text))]
    headings = [i for i, f in enumerate(fragments) if _REGION.match(f.text)]
    if len(limits) != 1 or len(headings) != 1:
        return None
    start = headings[0]
    region = [fragments[start]]
    # В PDF между частями пункта на соседних страницах может быть колонтитул с номером.
    for part in fragments[start + 1:start + 3]:
        if part.source.clause_number or part.source.page_number != region[0].source.page_number + 1:
            break
        if not part.text.isdigit():
            region.append(part)
            break
    definition = " ".join(" ".join(f.text.split()) for f in region)
    roads = _ROADS.search(definition)
    if (not roads or not re.fullmatch(r"(?: Подъездным участком [^.]+\. Участком съезда [^.]+\.)?",
                                      definition[roads.end():], re.I)
            or re.search(r"\b(?:парков\w*|двор\w*|стоянк\w*|дополнительно)\b", definition, re.I)
            or re.search(r"(?m)^\s*[-–—]\s*(?!подъездные|платные)\w", region[-1].text, re.I)):
        return None
    if any(_OTHER_AREA.search(" ".join(f.text.split())) for f in fragments):
        return None
    fragment, restriction = limits[0]
    primary = _source(policy, fragment, restriction)
    support = [_source(policy, f) for f in region]
    if evidence.casefold().rstrip(".!;").endswith("вне платного участка"):
        return _condition(primary, support, "Полис включает также подъездные участки и участки съезда.",
                          None, LOCATION)
    condition = _condition(primary, support,
                           "Событие произошло вне территории страхования. Полис действует только в её пределах.",
                           evidence)
    condition["outside_territory"] = True
    return condition


def apply_kasko_conditions(policy, clauses, event_id, facts):
    """Добавить отдельные индивидуальные ограничения перед общими пунктами."""
    if event_id == "accident" and (single := _single_participant(policy, clauses, facts)):
        clauses.insert(0, single)
    if event_id in ("accident", "parking") and (territory := _territory(policy, facts)):
        clauses.insert(0, territory)
