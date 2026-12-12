"""Пять вымышленных диалогов. Запуск вручную расходует квоту GigaChat."""

import os
from time import monotonic
from unittest.mock import patch

from dotenv import load_dotenv

from checks.policy_probe import EVENTS
from policy_analysis.agent.gigachat import DEFAULT_GIGACHAT_MODEL, create_model
from policy_analysis.analysis import analyze
from policy_analysis.clause_references import extract_clause_fragments
from policy_analysis.models import Policy, PolicyPage


TERMS = {
    "accident": "1. ДТП покрывается.\n2. ДТП не покрывается при обоюдной вине участников ДТП.",
    "parking": "1. Покрывается повреждение на парковке при столкновении с другим автомобилем.",
    "theft": "1. Угон автомобиля покрывается.\n2. Не возмещается угон, если ключи остались в машине.",
    "hail": "1. Покрывается ущерб от града.",
    "vandalism": "1. Вандализм не покрывается.",
}
FOLLOWUPS = {
    "accident": ("обоюдн", "Установлена обоюдная вина обоих участников ДТП."),
    "parking": ("друг", "Да, на видео видно, как другой автомобиль задел дверь моей машины."),
}
EXPECTED = {
    "accident": ("denied", "2"), "parking": ("payout", "1"), "theft": ("payout", "1"),
    "hail": ("payout", "1"), "vandalism": ("denied", "1"),
}


def check(event, factory):
    pages = (PolicyPage(1, TERMS[event]),)
    doc_id = "a" * 64
    policy = Policy(doc_id, "fixture.pdf", pages, extract_clause_fragments(pages, doc_id))
    payload = {"facts": EVENTS[event]}
    with patch("policy_analysis.analysis.read_uploaded_policy", return_value=policy):
        result = analyze(payload, factory)
        if result.get("event_id") != event:
            return False, result["status"]
        if event in FOLLOWUPS:
            topic, answer = FOLLOWUPS[event]
            question = result.get("question") or ""
            if topic not in question.lower() or result.get("verdict"):
                return False, "нет ожидаемого уточнения"
            result = analyze({**payload, "event_id": event,
                              "clarifications": [{"question": question, "answer": answer}]}, factory)
    verdict = result.get("verdict") or {}
    citations = verdict.get("citations", [])
    if not citations:
        return False, result["status"]
    basis = citations[0]
    source = basis["source"]
    outcome = (verdict.get("outcome"), source["clause_number"])
    ok = (outcome == EXPECTED[event] and source["document_id"] == doc_id and source["page"] == 1
          and bool(basis["quote"]) and basis["quote"] in TERMS[event])
    return ok, outcome


if __name__ == "__main__":
    load_dotenv(".env")
    if not os.getenv("GIGACHAT_CREDENTIALS"):
        raise SystemExit("Не настроен GIGACHAT_CREDENTIALS")
    print(os.getenv("GIGACHAT_MODEL") or DEFAULT_GIGACHAT_MODEL, flush=True)
    failed = False
    for event in EVENTS:
        started = monotonic()
        passed, detail = check(event, lambda: create_model(timeout=8, max_retries=0))
        print(event, "OK" if passed else "FAIL", detail, round(monotonic() - started, 1), flush=True)
        failed |= not passed
        if detail == "error":
            break
    raise SystemExit(int(failed))
