"""Отделяем вопросы о терминах от сведений о происшествии."""

import re

from policy_analysis.retrieval import event_is_stated, user_statements


_TERMS = {
    "франшиза": "Франшиза — часть ущерба, которую по условиям полиса оплачивает сам страхователь. "
                "Порядок расчёта зависит от вида франшизы.",
    "обоюдная вина": "Обоюдная вина означает, что в ДТП признали виновными обоих участников.",
    "страховая сумма": "Страховая сумма — установленный договором предел возмещения. "
                       "Размер конкретной выплаты зависит от ущерба и условий полиса.",
    "лимит": "Лимит ограничивает размер возмещения по конкретному риску или случаю.",
    "износ": "Износ отражает снижение стоимости деталей по мере их эксплуатации.",
}
_DEFINITION = re.compile(
    r"(?:а )?(?:что такое|что значит|что означает|объясни(?:те)?(?:,? пожалуйста)?,? что такое) "
    r"(.+?)(?: вообще| простыми словами)?[?.!]*"
)


def definition(answer):
    match = _DEFINITION.fullmatch(" ".join(answer.casefold().split()))
    return _TERMS.get(match[1]) if match else None


_DOUBT = re.compile(r"\b(?:возможно|вероятно|предположительно|не уверен[аы]?|может быть|кажется)\b", re.I)
_DENIAL = re.compile(r"\bне (?:было|произошло|случилось|подтвердил[ао]сь)\b", re.I)
_NEGATED_DAMAGE = re.compile(r"\b(?:не|без|нет)\s+$", re.I)
_DAMAGE = re.compile(
    r"\b(?:повреж|повред|помя|вмят|царап|поцарап|разби|трещ|трес|скол|удар|задел|"
    r"столкн|врезал|ущерб|разлетел|лопнул|выбил|пробил|дтп|пострад|сломал|разруш|смял)", re.I,
)


_VEHICLE = r"(?:машин[ауые]|автомобил[ьяею]|авто|тс)"
_THEFT = r"(?:угнали|угнал[аи]?|украл[аи]?|похитил[аи]?|похищен[аоы]?|угнан[аоы]?)"
_VEHICLE_THEFT = re.compile(
    rf"\b(?:{_VEHICLE}\s+(?:(?:был[ао]?|ночью)\s+)?{_THEFT}|"
    rf"{_THEFT}\s+(?:(?:мо[йюёе]|наш[уе]?)\s+)?{_VEHICLE}|(?:угон|хищение|кража)\s+{_VEHICLE})\b"
)
_NO_CRASH = re.compile(r"\b(?:дтп(?: и дополнительных опций)? (?:нет|не было)|без дтп|не было дтп)\b")
_UNCERTAIN = re.compile(r"\?|\b(?:ли|если|либо|или|наверное|неизвестно|неясно|кажется|может|не|нет|без)\b")


def schedule_event(facts: str) -> str | None:
    """Выбирает тему сравнения только по однозначному рассказу пользователя."""
    text = user_statements(facts).casefold()
    text = _NO_CRASH.sub("", text)
    text = re.sub(r"\b(?:дополнительных опций нет|без дополнительных опций)\b", "", text)
    if _DOUBT.search(text) or _UNCERTAIN.search(text):
        return None
    if any(event_is_stated(e, text) for e in ("hail", "fire", "flood", "animal", "fallen_tree")):
        return None
    events = set()
    for sentence in re.split(r"[.!;\n]", text):
        contents = re.search(r"\b(?:из|от|у)\s+(?:\w+\s+){0,3}" + _VEHICLE + r"\b", sentence)
        if _VEHICLE_THEFT.search(sentence) and not contents:
            events.add("theft")
        if _DAMAGE.search(sentence):
            if re.search(r"\bопасн\w* гидрометеорологическ\w* явлени\w*", sentence):
                events.add("weather")
            if (re.search(r"\bтреть\w* лиц\w*", sentence)
                    and re.search(r"\b(?:умышленно|намеренно|специально)\b", sentence)):
                events.add("vandalism")
        if (re.search(r"\b(?:вне|за пределами) дорог\w*", sentence)
                and re.search(r"\b(?:столкн|врезал|наезд|въехал\w* в)", sentence)):
            events.add("offroad")
    if len(events) != 1:
        return None
    event = events.pop()
    if any(event != kind and event_is_stated(label, text)
           for kind, label in (("theft", "theft"), ("vandalism", "vandalism"), ("offroad", "accident"))):
        return None
    return event


def incident_reported(event_id, facts):
    """Консервативный фильтр перед оценкой модели, без текста вопросов агента."""
    statements = user_statements(facts)
    if event_id == "vandalism" and schedule_event(statements) == "vandalism":
        return True
    if event_id == "theft" and re.search(r"\bпохитил\w*", statements, re.I):
        return schedule_event(statements) == "theft"
    if not event_is_stated(event_id, statements):
        return False
    for sentence in re.split(r"[.!?\n]+", statements):
        if not event_is_stated(event_id, sentence):
            continue
        # «Возможно, машину угнали» и «Было ДТП, возможно, виноват я» различаются.
        for doubt in _DOUBT.finditer(sentence):
            if event_is_stated(event_id, sentence[doubt.end():]):
                return False
        for denial in _DENIAL.finditer(sentence):
            before = sentence[:denial.start()].rstrip()
            if before and event_is_stated(event_id, before.split(",")[-1]):
                return False
    if event_id in {"parking", "glass"}:
        return any(not _NEGATED_DAMAGE.search(statements[:match.start()])
                   for match in _DAMAGE.finditer(statements))
    return True
