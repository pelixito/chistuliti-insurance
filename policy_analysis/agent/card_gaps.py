"""Отдельные пробелы по событиям, даже когда выбор в полисе один."""

import re

from policy_analysis.retrieval import _quote
from .card_sources import _PERSONAL_DATA, _PRIVATE
from .gap_candidates import default_range_gap
from .kasko_selection import closed_selection


_SUMMARY = re.compile(r"ключевой\s+информационный\s+документ\b|раздел\s+I\.\s*что\s+застраховано", re.I)


_OMITTED = re.compile(
    r'(?:\d+(?:\.\d+)*\.? )?(?:страховой )?риск [«"]([^«»"]{2,65})[»"] '
    r'не (?:включ[её]н(?: в (?:полис|договор))?|выбран|застрахован)\.', re.I,
)


def explicit_policy_gaps(policy):
    """Только прямо невыбранный риск, без расшифровки внешних ссылок."""
    whole = " ".join(" ".join(page.text.split()) for page in policy.pages).casefold()
    for fragment in policy.clause_fragments:
        text = " ".join(fragment.text.split())
        match = _OMITTED.fullmatch(text)
        if (not match or whole.count(match[1].casefold()) != 1
                or _PRIVATE.search(text) or _PERSONAL_DATA.search(text)):
            continue
        yield {"label": "Пробел покрытия",
               "value": f"Риск «{match[1]}» не выбран. На защиту по нему рассчитывать нельзя. Уточните у страховщика, можно ли его добавить.",
               "citations": [{"role": "basis", **_quote(fragment, policy, {"document_kind": "policy"})}]}


def kasko_card_gaps(policy, rules, proposed):
    """Сохранить проверяемое основание по каждому событию до общей проверки модели."""
    candidates = []
    selected = None
    for event in ("hail", "vandalism", "theft"):
        row = default_range_gap(policy, rules, event=event)
        if not row:
            continue
        choice, *terms = row["citations"]
        if selected is None:
            selected = closed_selection(policy, choice)
            if not selected and any(_SUMMARY.search(f.text) for f in policy.clause_fragments):
                # Сводка присутствует, но полноту и согласованность выбора не подтвердили.
                return proposed
        if event == "theft":
            if not selected:
                continue
            row = {
                "label": "Пробел покрытия",
                "value": "В правилах угон предусмотрен как отдельный риск. В полисе и разделе "
                         "«Что застраховано?» выбран лишь пункт о ДТП. Защита от угона этим "
                         "выбором не предусмотрена. Уточните у страховщика, есть ли отдельное "
                         "покрытие угона или как его подключить.",
                "citations": [*selected, *terms],
            }
        candidates.append(row)

    # Сравниваем с предложениями модели, но не удаляем разные подпункты
    # правил из-за общего пункта полиса или общего перечня по умолчанию.
    bases = [row["citations"][-1] for row in candidates]
    bases.extend(c for row in candidates for c in row["citations"]
                 if c["source"]["document_kind"] == "policy")
    remaining = [row for row in proposed if not any(
        c["source"] == b["source"] and (c["quote"] in b["quote"] or b["quote"] in c["quote"])
        for c in row["citations"] for b in bases
    )]
    return candidates + remaining
