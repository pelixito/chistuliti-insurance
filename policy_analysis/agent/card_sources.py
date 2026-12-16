"""Короткие ссылки черновика на выданные части полиса и правил."""

import re

from .gigachat import _PERSONAL_DATA


_PRIVATE = re.compile(
    r"\b(?:Ф\.?\s?И\.?\s?О|паспорт\w*|СНИЛС|телефон\w*|VIN|ВИН|адрес\w*|дата рождения)\b"
    r"|\b(?:полис\w*|договор\w*)\s*№\s*\w|\[скрыто\]|\b\d{9,20}\b"
    r"|\b[а-яё-]+\s+[а-яё-]+\s+[а-яё-]+(?:вич|вна|ична)\b"
    r"|\b[а-яё-]+\s+[а-яё]\.\s*[а-яё]\.|\b[а-яё]\.\s*[а-яё]\.\s*[а-яё-]+",
    re.I,
)
_BOUNDARY = re.compile(
    r"(?<=[.!?…])\s+(?!(?:Кроме|Исключени\w*|За исключением|Однако|При этом)\b)(?=[А-ЯЁA-Z«])"
)


def _can_quote(text):
    return bool(0 < len(text) <= 400 and not _PERSONAL_DATA.search(text) and not _PRIVATE.search(text))


# Закрытые формулировки отдельных записей договора. Номер и страница произвольны.
_DMS_NAME = r"добровольно(?:е|го)\s+медицинско(?:е|го)\s+страховани[ея]"
_DMS_PROGRAM = rf"программа\s+(?:ДМС|{_DMS_NAME})"
_NUMBER_WORD = (
    r"один|одна|два|две|три|четыре|пять|шесть|семь|восемь|девять|десять|"
    r"[а-яё]{2,6}надцать|двадцать|тридцать|сорок|(?:пять|шесть|семь|восемь)десят|девяносто|"
    r"сто|двести|триста|четыреста|(?:пять|шесть|семь|восемь|девять)сот|тысяч[аи]?|миллион(?:а|ов)?"
)
_RUBLES = (r"(?P<amount>(?:\d{1,3}(?:\s+\d{3})+|\d+)(?:[.,]\d{1,2})?)"
           rf"(?:\s+\((?:{_NUMBER_WORD})(?:\s+(?:{_NUMBER_WORD})){{0,10}}\))?"
           r"\s*(?P<currency>руб(?:лей|ля|ль)?|₽)\.?")
_MEDICAL_RECORDS = {
    "Страховщик": re.compile(
        r"страховщик\s*:?\s+(?P<value>(?:ООО|АО|САО|ПАО|общество\s+с\s+ограниченной\s+ответственностью)"
        r"\s+«[^«»\n]{1,90}»)(?=\.?$|,\s*лицензи)", re.I),
    "Вид страхования": re.compile(
        rf"(?:страховой\s+риск|вид\s+страхования)\s*:\s*(?P<value>{_DMS_NAME}|ДМС)\.?$", re.I),
    "Программа ДМС": re.compile(
        rf"{_DMS_PROGRAM}(?:\s+\(далее\s+Программа\s+ДМС\))?\s*:\s*"
        rf"(?:{_DMS_PROGRAM}\s+)?(?P<value>«(?:[^«»]|«[^«»]+»)+»)"
        r"(?:\s+\(приложение\s*№?\s*\d+\s+к\s+договору(?:\s+страхования)?\))?\.?$", re.I),
    "Территория": re.compile(
        r"территория\s+(?:оказания\s+[^:]{1,80}\(территория\s+страхования\)|страхования)"
        r"\s*:\s*(?P<value>Российская\s+Федерация|РФ)\.?$", re.I),
    "Страховая премия": re.compile(
        r"(?:общая\s+)?страховая\s+премия(?:\s+по\s+договору\s+страхования)?\s*:\s*" + _RUBLES + "$", re.I),
    "Страховая сумма": re.compile(
        r"страховая\s+сумма\s*:\s*" + _RUBLES +
        r"(?P<aggregate>\s+Страховая\s+сумма\s+является\s+агрегатной\.)?"
        r"(?=$|\s+Иные\s+лимиты\b)", re.I),
}


def medical_records(policy):
    """Вернуть однозначные записи для приоритетного отбора и проверки второй моделью."""
    records = {}
    conflicts = set()
    for index, fragment in enumerate(policy.clause_fragments):
        body = re.sub(r"^\d+(?:\.\d+)*[.)]?\s+", "", fragment.text)
        for label, pattern in _MEDICAL_RECORDS.items():
            match = pattern.match(body)
            if not match:
                continue
            start = len(fragment.text) - len(body)
            quote = fragment.text[:start + match.end()]
            if not _can_quote(quote) or re.search(r"__|\b(?:не\s+выбрана|не\s+указана|если|например)\b", quote, re.I):
                continue
            if "amount" in match.groupdict():
                value = match["amount"] + " " + match["currency"]
                if match.groupdict().get("aggregate"):
                    value += ", сумма агрегатная"
            else:
                value = match["value"]
            value = " ".join(value.split())
            if label in records and value != records[label][1]:
                conflicts.add(label)
            records[label] = (index, value, quote)
            break
    return {i: {"label": label, "value": value, "quote": quote}
            for label, (i, value, quote) in records.items() if label not in conflicts}


def card_sources(sources, fragments):
    """Выдать короткие ID и отдельно сохранить их точные локальные основания."""
    offered = {}
    references = {}
    for index, fragment in fragments.items():
        prefix = "P" if sources[index][1] == "policy" else "R"
        key = f"{prefix}{index}"
        if _can_quote(fragment.text):
            offered[index] = {"source_id": key}
            references[key] = {"index": index, "quote": fragment.text}
            continue
        # Нельзя раскрыть весь фрагмент по ID, если в нём встречаются реквизиты.
        parts = {}
        for number, text in enumerate(_BOUNDARY.split(fragment.text), 1):
            if not _can_quote(text) or not re.search(r"[а-яёa-z]{2}", text, re.I):
                continue
            part = f"{key}.{number}"
            parts[part] = text[:48]
            references[part] = {"index": index, "quote": text}
        offered[index] = {"source_parts": parts}
    return offered, references


def expand_sources(items, references, *, gaps=False):
    """Развернуть только полные ссылки. Старые цитаты независимо проверяет карточка."""
    if not isinstance(items, list):
        return []
    result = []
    for row in items[:30]:
        if not isinstance(row, dict):
            continue
        if row.keys().isdisjoint({"source_id", "also_id", "policy_id", "rules_id"}):
            result.append(row)
            continue
        if gaps:
            if row.keys() != {"consequence", "next_step", "policy_id", "rules_id"}:
                continue
            keys = [row["policy_id"], row["rules_id"]]
        else:
            if "source_id" not in row or row.keys() - {"label", "value", "source_id", "also_id"}:
                continue
            keys = [row["source_id"]]
            if "also_id" in row:
                keys.append(row["also_id"])
        if not all(isinstance(k, str) and k in references for k in keys) or len(set(keys)) != len(keys):
            continue
        if gaps:
            result.append({**row, "policy": references[keys[0]], "rules": references[keys[1]]})
        else:
            result.append({**row, "citations": [references[k] for k in keys]})
    return result
