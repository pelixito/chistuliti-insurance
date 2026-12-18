"""Запрос даты, от которой зависит редакция правил, без угадывания редакции."""

import re
from datetime import datetime

DATE_QUESTION = "Когда вы приняли предложение страховщика (дата акцепта или заключения договора)?"
DATE_HINT = ("Уточните дату акцепта или заключения договора. Запросите у страховщика правила, "
             "действовавшие для вашего полиса на эту дату.")
_CONDITION = re.compile(
    r"\bправил(?:а|ам|ами|ах)?\b[^!?;]{0,180}?\bв\s+редакции\s*,?\s*"
    r"(?:действующ\w+\s+)?на\s+(?:дату|момент)\s+"
    r"(?:акцепта|заключения\s+дого(?:-\s*)?вора)\b", re.I)
_DATE = r"(\d{1,2}\.\d{1,2}\.\d{4})"
_EXPLICIT = re.compile(
    r"\b(?:дата\s+(?:акцепта|заключения\s+договора)|договор\s+заключ[её]н|"
    r"заключил[аи]?\s+договор|акцептовал[аи]?)\s*[:—-]?\s*" + _DATE + r"\b", re.I)


def date_condition(text):
    if re.search(r"\b(?:не\s+применяются\s+правила|правила\s+страхования\s+не\s+применяются)\b", text, re.I):
        return None
    match = _CONDITION.search(text)
    return match[0] if match else None


def acceptance_followup(policy, payload):
    """Дата клиента нужна для уточнения у страховщика, она не определяет версию PDF."""
    for part in policy.clause_fragments:
        if quote := date_condition(part.text):
            break
    else:
        return None

    answers = [t["answer"].strip() for t in payload.get("clarifications", [])
               if t["question"].strip() == DATE_QUESTION]
    dates = set(_EXPLICIT.findall(payload["facts"]))
    for page in policy.pages:
        dates.update(_EXPLICIT.findall(page.text))
    for answer in answers:
        dates.update(_EXPLICIT.findall(answer))
        if plain := re.fullmatch(_DATE, answer):
            dates.add(plain[1])
    valid = set()
    for date in dates:
        try:
            valid.add(datetime.strptime(date, "%d.%m.%Y").strftime("%d.%m.%Y"))
        except ValueError:
            continue
    source = {"document_id": policy.document_id, "document_kind": "policy",
              "source_file": policy.source, "page": part.source.page_number,
              "clause_number": part.source.clause_number}
    result = {"status": "insufficient_evidence", "verdict": None,
              "citations": [{"role": "basis", "quote": quote, "source": source}]}
    if len(valid) == 1:
        result["message"] = (
            f"Для проверки на {next(iter(valid))} нужна точная редакция правил. "
            "Попросите у страховщика её номер и дату утверждения. Одной даты заключения недостаточно."
        )
    elif answers or valid:
        result["message"] = DATE_HINT
    else:
        result.update(message="От даты заключения договора зависит, какие правила нужно проверить.",
                      question=DATE_QUESTION)
    return result
