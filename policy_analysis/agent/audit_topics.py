"""Тематический поиск по текущей паре PDF. Наличие упоминания не доказывает покрытие."""

import re
from functools import lru_cache

from ..retrieval import _quote
from ..semantic_features import embed
from .card_sources import _PERSONAL_DATA, _PRIVATE

# Название, смысловой запрос и обязательная опора в тексте найденного пункта.
_COMMON = (
    ("Лимиты", "лимит страховая сумма предел выплаты", r"лимит|страхов\w+ сумм|предельн\w+ размер"),
    ("Срок обращения", "срок уведомления о страховом случае", r"уведом|известить|срок обращен"),
    ("Документы", "документы для получения выплаты", r"перечень документ|представ\w+ документ|справк"),
)
_TOPICS = {
    "kasko": (
        ("Град и стихия", "град стихийное бедствие", r"град(?:а|ом|ин\w*)?\b|стихийн|природн\w+ явлен"),
        ("Угон", "угон хищение автомобиля ключи", r"угон|хищен|краж|похищ"),
        ("Вандализм", "вандализм действия третьих лиц", r"вандализм|действи\w+ третьих лиц"),
        ("Неизвестный виновник", "виновник ДТП не установлен", r"неустановлен|не установлен|неизвестн\w+ (?:лиц|винов)|отсутствует информац\w+ о лиц"),
        ("Обоюдная вина", "обоюдная вина участников ДТП", r"обоюдн|вина обоих"),
        ("Парковка", "повреждение на парковке стоянке", r"парковк|стоянк|припаркован"),
        ("Франшиза", "франшиза собственное участие", r"франшиз|собственн\w+ участи"),
        ("Водители", "лица допущенные к управлению", r"допущен\w+ к управлен|список водител"),
        ("Эвакуация", "эвакуатор буксировка", r"эвакуа|буксир"),
        ("Ремонт", "восстановительный ремонт СТОА", r"ремонт|стоа\b"),
        ("Полная гибель", "полная гибель годные остатки", r"полн\w+ гибел|годн\w+ остатк"),
    ),
    "osago": (
        ("Имущество", "вред имуществу потерпевшего", r"имуществ"),
        ("Жизнь и здоровье", "вред здоровью потерпевшего", r"здоровь|потерпевш\w+ умер"),
        ("Оформление ДТП", "извещение о ДТП без полиции", r"европротокол|извещени\w+ о|без участия сотрудник"),
        ("Восстановление", "направление на ремонт", r"ремонт"),
    ),
    "dms": (
        ("Клиники", "медицинская организация клиника", r"клиник|медицинск\w+ организац"),
        ("Согласование", "предварительное согласование услуг", r"согласован|согласовыва"),
        ("Направление", "направление врача", r"направлени\w+ (?:врача|на)"),
        ("Госпитализация", "операция стационар госпитализация", r"стационар|госпитализ"),
        ("Лекарства", "лекарства в аптеке", r"лекарств|медикамент|аптек"),
    ),
}


@lru_cache(maxsize=3)
def _queries(product):
    if product not in _TOPICS:
        return {}
    return {name: (embed(query), re.compile(r"\b(?:" + pattern + ")", re.I))
            for name, query, pattern in _TOPICS[product] + _COMMON}


def find_topics(product, policy, rules):
    queries = _queries(product)
    hits = {name: {} for name in queries}
    for kind, doc in (("policy", policy), ("rules", rules)):
        if not doc or not queries:
            continue
        scores = {}
        for index, part in enumerate(doc.clause_fragments):
            page = part.source.page_number
            if (part.source.document_id != doc.document_id or not 1 <= page <= len(doc.pages)
                    or not 10 <= len(part.text) <= 1400 or part.text not in doc.pages[page - 1].text
                    or _PERSONAL_DATA.search(part.text) or _PRIVATE.search(part.text)):
                continue
            text = " ".join(part.text.split())
            vector = None
            for name, (query, pattern) in queries.items():
                if not pattern.search(text):
                    continue
                if vector is None:
                    vector = embed(text)
                score = sum(a * b for a, b in zip(vector, query))
                if score > scores.get(name, -1):
                    scores[name] = score
                    hits[name][kind] = index
    return hits


def topic_rows(hits, policy, rules):
    rows = []
    for name, indices in hits.items():
        citations = []
        for kind, index in indices.items():
            doc = policy if kind == "policy" else rules
            citations.append({"role": "basis", **_quote(doc.clause_fragments[index], doc, {"document_kind": kind})})
        rows.append({"label": name, "citations": citations})
    return rows
