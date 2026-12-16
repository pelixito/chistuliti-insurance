"""Строгий разбор одного объекта JSON из ответа модели."""

import json
import re


_FENCED_OBJECT = re.compile(r"```(?:[ \t]*json)?[ \t]*\r?\n(.*)\n[ \t]*```", re.IGNORECASE | re.DOTALL)


def _unique_keys(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Повтор ключа в ответе модели")
    return result


def _invalid_constant(_):
    raise ValueError("NaN и Infinity недопустимы в JSON")


def response_object(content: object) -> dict | None:
    """Снять только внешнее ограждение Markdown. Неполные ответы не восстанавливать."""
    if not isinstance(content, str):
        return None
    content = content.strip()
    if match := _FENCED_OBJECT.fullmatch(content):
        content = match[1]
    try:
        result = json.loads(content, object_pairs_hook=_unique_keys, parse_constant=_invalid_constant)
    except (ValueError, RecursionError):
        return None
    return result if isinstance(result, dict) else None
