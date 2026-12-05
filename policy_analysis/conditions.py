"""Поддерживаемые проверки дат и франшизы для учебного КАСКО."""

import re
from datetime import date


_DATE = r"(?:\d{1,2}[./]\d{1,2}[./]\d{4}|\d{4}-\d{2}-\d{2})"
_AMOUNT = r"[0-9]+(?:[ \u00a0\u202f][0-9]{3})*"
_RUBLES = r"(?:руб(?:\.|л\w*)?(?!\w)|₽)"
_GLOBAL_PERIOD_LABEL = r"\bсрок\s+и\s+территория\b"
_PERIOD_LABEL = (
    r"\b(?:(?:срок|период)\s+действия(?:\s+(?:договора|полиса|страхования|покрытия))?"
    r"|(?:договор|полис|страхование|покрытие)\s+действует)"
    rf"|{_GLOBAL_PERIOD_LABEL}"
)
_PERIOD = re.compile(
    rf"(?:{_PERIOD_LABEL})\s*[:—–-]?\s*(?:с\s+)?(?P<start>{_DATE})"
    rf"(?P<boundary>\s+(?:по|до)\s+|\s*[—–-]\s*)"
    rf"(?P<end>{_DATE})\b(?!\s*(?:в\s+)?\d{{1,2}}:\d{{2}})(?:\s+(?P<inclusive>включительно))?",
    re.IGNORECASE,
)
_EVENT_DATE = re.compile(
    rf"\b(?:дата\s+(?:события|происшествия)|событие\s+произошло|машину\s+(?:угнали|побило\s+градом))"
    rf"\s*[:—–-]?\s*({_DATE})\b",
    re.IGNORECASE,
)
_LOSS = re.compile(
    rf"\b(?:ущерб(?:\s+составил)?|(?:сумма|размер)\s+ущерба|стоимость\s+ремонта)"
    rf"\s*[:—–-]?\s*({_AMOUNT})\s*{_RUBLES}(?!\s*(?:или|либо|,?\s*а\s+))",
    re.IGNORECASE,
)
_DATE_ANSWER = re.compile(rf"(?:это\s+было\s+)?(?P<value>{_DATE})\.?", re.IGNORECASE)
_LOSS_ANSWER = re.compile(
    rf"(?:(?:ущерб(?:\s+составил)?|ремонт\s+стоит|стоимость\s+ремонта)\s*[:—–-]?\s*)?"
    rf"(?P<amount>{_AMOUNT})(?:\s*(?P<thousands>тыс(?:\.|яч(?:а|и)?)?))?(?:\s*{_RUBLES})?\.?",
    re.IGNORECASE,
)
_DEDUCTIBLE_TYPE = re.compile(r"\b(?P<kind>безусловная|условная)\s+франшиза\b", re.IGNORECASE)
PERIOD_LABEL = re.compile(_PERIOD_LABEL, re.IGNORECASE)
GLOBAL_PERIOD_LABEL = re.compile(_GLOBAL_PERIOD_LABEL, re.IGNORECASE)
DATE_QUESTION = "Какова дата страхового события (ДД.ММ.ГГГГ)?"
LOSS_QUESTION = "Какова сумма ущерба в рублях?"


def _date(value: str) -> date | None:
    try:
        if "-" in value:
            return date.fromisoformat(value)
        day, month, year = map(int, re.split(r"[./]", value))
        return date(year, month, day)
    except ValueError:
        return None


def period_from_text(text: str) -> tuple[str, str, bool] | None:
    periods = set()
    for match in _PERIOD.finditer(text):
        start, end = _date(match["start"]), _date(match["end"])
        if start is not None and end is not None and start <= end:
            periods.add((start.isoformat(), end.isoformat(),
                         match["boundary"].strip().casefold() == "по" or match["inclusive"] is not None))
    return next(iter(periods)) if len(periods) == 1 else None


def without_policy_period(text: str) -> str:
    return _PERIOD.sub("", text)


def deductible_type(text: str) -> str | None:
    kinds = {match["kind"].casefold() for match in _DEDUCTIBLE_TYPE.finditer(text)}
    return next(iter(kinds)) if len(kinds) == 1 else None


def read_case_facts(text: str, clarifications=()) -> dict:
    """Выделить однозначные факты из описания и ответы на конкретные вопросы."""
    dates = {_date(value) for value in _EVENT_DATE.findall(text)}
    losses = {int("".join(value.split())) for value in _LOSS.findall(text)}
    for turn in clarifications:
        answer = turn["answer"].strip()
        if turn["question"].strip() == DATE_QUESTION:
            if match := _DATE_ANSWER.fullmatch(answer):
                dates = {_date(match["value"])}
        elif turn["question"].strip() == LOSS_QUESTION:
            if match := _LOSS_ANSWER.fullmatch(answer):
                amount = int("".join(match["amount"].split()))
                losses = {amount * (1000 if match["thousands"] else 1)}
    return {
        "event_date": next(iter(dates)) if len(dates) == 1 else None,
        "loss_rub": next(iter(losses)) if len(losses) == 1 else None,
    }
