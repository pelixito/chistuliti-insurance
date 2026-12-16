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
