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


def incident_reported(event_id, facts):
    """Консервативный фильтр перед оценкой модели, без текста вопросов агента."""
    statements = user_statements(facts)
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
