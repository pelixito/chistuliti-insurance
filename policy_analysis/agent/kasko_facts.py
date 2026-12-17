"""Явные факты для сверки с купленным риском КАСКО."""

import re

from policy_analysis.retrieval import user_statements


_CAR = r"(?:машин[ау]|автомобил[ья]|авто|тс)"
_PART = rf"(?:{_CAR}|капот|крыш[ау]|двер[ьи]|кузов|стекло|бампер|крыло)(?: машины| автомобиля)?"
_DAMAGE = r"(?:повредил|помял|побил|разбил|пробил|поцарапал)"
_POLICE = r"полиция (?:подтвердила|зафиксировала|установила|зарегистрировала)"
_OBJECT = r"(?:машины|автомобиля|тс)"
_INTENT = rf"умышленное повреждение(?: {_OBJECT}| имущества)?"
_THEFT = r"(?:угнали|украли|похитили)"
_EVENT = {
    "hail": re.compile(rf"(?:градом {_DAMAGE}о {_PART}|град {_DAMAGE} {_PART}|{_PART} (?:{_DAMAGE}о? градом|{_DAMAGE} град))"),
    "theft": re.compile(
        rf"(?:(?:у меня )?(?:{_CAR} {_THEFT}|{_THEFT} {_CAR})|"
        rf"{_POLICE} (?:(?:угон|факт угона)(?: {_OBJECT})?|(?:хищение|кражу|факт хищения|факт кражи) {_OBJECT})|"
        rf"угон(?: {_OBJECT})? (?:подтвержден|зарегистрирован|зафиксирован) полицией)"
    ),
    "vandalism": re.compile(
        rf"(?:{_POLICE} (?:{_INTENT}|факт умышленного повреждения(?: {_OBJECT}| имущества)?)|"
        rf"{_INTENT} (?:подтверждено|зафиксировано|установлено) полицией)"
    ),
}

# Допустимые сопутствующие сведения не заменяют подтверждение самого события.
_PLACE = (
    r"(?:на|во?|с|у|по|за|возле|около|рядом с) (?:[а-я-]+(?:ого|ом|ой|ей) )?"
    r"(?:трасс[еы]|дорог[еи]|парковк[еи]|стоянк[еи]|пункта оплаты|вокзал[ае]|дом[ае]|двор[аеу]|"
    r"магазин[ае]|гараж[ае]|центр[ае]|площадк[еи]|улиц[еы]|мост[ау]|шоссе|работ[еы]|город(?:ом|[ае]))"
)
_LOCATION = re.compile(rf"^(?:{_PLACE}) | (?:{_PLACE})$")
_CONTEXT = {
    "hail": re.compile(r"(?:только град|пока ехал[аи]?)"),
    "theft": re.compile(
        rf"(?:{_CAR} исчезл[ао]?(?: с площадки)?|{_CAR} не найден[ао]?|только (?:эта|этот) (?:оферта|полис))"
    ),
    "vandalism": re.compile(rf"(?:кто-то|неизвестный) {_DAMAGE} {_PART}(?: ключом)?"),
}
_PAYMENT_QUESTION = re.compile(
    r"(?:(?:это|ремонт|ущерб|мне) )?(?:"
    r"(?:оплатят|возместят|покроет|компенсируют)(?: ли)?(?: полис| каско| ремонт| ущерб| стоимость (?:машины|автомобиля))?"
    r"|(?:(?:положен[оа]|будет|есть)(?: ли)?|(?:как|можно ли) (?:получить|рассчитывать на)) "
    r"(?:мне )?(?:страхов(?:ая|ую|ое) )?(?:компенсаци[яю]|выплат[ау]|возмещение)(?: за ремонт| по каско)?)"
)
_CRASH = r"(?:дтп|столкновени[яй]|аварии)"
_OPTIONS = r"(?:дополнительн(?:ых опций|ого покрытия|ой опции)|допопци[ий]|расширений)"
_ABSENT = r"(?:нет|не было|отсутствуют|отсутствует)"


def _absence(subject):
    return re.compile(rf"(?:{subject} {_ABSENT}|{_ABSENT} {subject}|без {subject})")


_NO_CRASH = _absence(_CRASH)
_NO_OPTIONS = _absence(_OPTIONS)
_NOT_SELECTED = re.compile(
    r"(?:дополнительные опции|допопции|дополнительное покрытие) "
    r"не (?:выбран[ыо]|подключен[ыо]|подключал[аи]?|покупал[аи]?)"
)
_NEITHER = _absence(rf"(?:{_CRASH} и {_OPTIONS}|{_OPTIONS} и {_CRASH})")


_PAIRED_NEGATION = re.compile(
    rf"(?:{_NO_CRASH.pattern} и {_NO_OPTIONS.pattern}|{_NO_OPTIONS.pattern} и {_NO_CRASH.pattern})"
)
_NI_PAIR = rf"(?:ни {_CRASH},? ни {_OPTIONS}|ни {_OPTIONS},? ни {_CRASH})"
_DOUBLE_NEGATION = re.compile(rf"(?:{_NI_PAIR} {_ABSENT}|{_ABSENT} {_NI_PAIR})")


def third_party_reported(evidence):
    """Одной полицейской записи без описания действий другого лица недостаточно."""
    for part in re.split(r"[.!?;,\n]+", evidence):
        text = " ".join(part.casefold().replace("ё", "е").split())
        if _CONTEXT["vandalism"].fullmatch(_LOCATION.sub("", text)):
            return True
    return False


def scope_evidence(event: str, facts: str) -> str | None:
    """Вернуть слова пользователя только при трёх явных непротиворечивых утверждениях."""
    if event not in _EVENT or not isinstance(facts, str):
        return None
    statements = user_statements(facts).strip()
    if not statements or len(statements) > 1000:
        return None
    happened = no_crash = no_options = False
    for sentence, punctuation in re.findall(r"([^.!?;\n]+)([.!?;]*)", statements):
        text = " ".join(sentence.casefold().replace("ё", "е").split())
        if "?" in punctuation:
            if not _PAYMENT_QUESTION.fullmatch(text):
                return None
            continue
        # В «ни ДТП, ни расширений не было» запятая связывает два отрицания.
        if _DOUBLE_NEGATION.fullmatch(text) or _PAIRED_NEGATION.fullmatch(text):
            no_crash = no_options = True
            continue
        for phrase in text.split(","):
            part = phrase.strip()
            # Место допустимо только при описании события, не при отрицании ДТП или опций.
            description = _LOCATION.sub("", part)
            if _EVENT[event].fullmatch(description):
                if happened:
                    return None
                happened = True
            elif _NEITHER.fullmatch(part):
                no_crash = no_options = True
            elif _NO_CRASH.fullmatch(part):
                no_crash = True
            elif _NO_OPTIONS.fullmatch(part) or _NOT_SELECTED.fullmatch(part):
                no_options = True
            elif not _CONTEXT[event].fullmatch(description):
                # Не отбрасываем незнакомую оговорку, даже если всё нужное уже найдено.
                return None
    return statements if happened and no_crash and no_options else None
