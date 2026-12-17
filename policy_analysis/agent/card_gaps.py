"""Отдельные пробелы по событиям, даже когда выбор в полисе один."""

import re

from .gap_candidates import default_range_gap
from .kasko_selection import closed_selection


_SUMMARY = re.compile(r"ключевой\s+информационный\s+документ\b|раздел\s+I\.\s*что\s+застраховано", re.I)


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
