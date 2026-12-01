"""Учебный анализ ограниченного набора формулировок, не страховое решение."""

import re


def analyze(policy, event_id):
    """Получить условия из учебного текста и вернуть результат по событию.

    Для hail факты заранее заданы в спецификации; произвольные полисы не поддерживаются.
    """
    if event_id not in {"hail", "wear", "theft"}:
        raise ValueError("Допустимые события: hail, wear, theft")
    clauses = []
    for page in policy["pages"]:
        for line in page["text"].splitlines():
            match = re.match(r"\s*(?:(\d+(?:\.\d+)*)\.\s*)?(.+?)\s*$", line)
            if not match:
                continue
            number, quote = match.groups()
            lower = quote.lower()
            exclusion = "не покрывается" in lower
            coverage = "покрывается ущерб от града" in lower
            if not (("град" in lower and (coverage or exclusion)) or ("износ" in lower and exclusion)):
                continue
            def amount(label):
                found = re.search(label + r"\s+([\d\s\u00a0]+)\s*руб", lower)
                return int(re.sub(r"\s", "", found.group(1))) if found else None
            limit, deductible = amount("лимит выплаты"), amount("франшиза")
            is_hail = "град" in lower
            explanation = ("Полис не покрывает ущерб от града." if is_hail else "Полис не оплачивает ущерб из-за естественного износа.") if exclusion else "Полис покрывает ущерб от града. Лимит и франшиза указаны в условии."
            clauses.append({"kind": "exclusion" if exclusion else "coverage", "quote": quote, "limit_rub": limit, "deductible_rub": deductible, "source": {"page": page["page"], "clause_number": number}, "explanation": explanation})
    return {"policy": policy, "clauses": clauses, "event_id": event_id, **simulate(event_id, clauses)}


def simulate(event_id, clauses):
    """Вернуть статус, вердикт и сообщение по событию и списку учебных Clause.

    Сценарий hail использует факты, заранее заданные в спецификации D7.
    Функция пока распознаёт только формулировки учебного примера.
    """
    if event_id not in {"hail", "wear", "theft"}:
        raise ValueError("Допустимые события: hail, wear, theft")
    relevant = [c for c in clauses if (event_id == "hail" and "град" in c["quote"].lower()) or (event_id == "wear" and "износ" in c["quote"].lower())]
    chosen = next((c for c in relevant if c["kind"] == "exclusion"), None)
    if chosen:
        outcome, reason = "denied", "Событие исключено из покрытия согласно указанному пункту."
    elif event_id == "hail" and any(c["kind"] == "coverage" for c in relevant):
        chosen = next(c for c in relevant if c["kind"] == "coverage")
        outcome, reason = "payout", "Град входит в покрытие, условия учебного сценария выполнены, применимых исключений не найдено."
    else:
        return {"status": "insufficient_evidence", "verdict": None, "message": "В учебном тексте не найдено достаточного основания для вердикта."}
    verdict = {"outcome": outcome, "reason": reason, **{key: chosen[key] for key in ("quote", "source", "limit_rub", "deductible_rub")}}
    return {"status": "decided", "verdict": verdict, "message": None}
