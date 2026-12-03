"""Локальные векторы страховых понятий и слов для поискового пилота."""

import math
import re
from hashlib import blake2b

# Синонимичные формулировки попадают в одну координату, независимо от словоформы.
_VEHICLE = re.compile(r"\b(?:автомобил|машин|транспортн\w+\s+средств|тс\b)\w*")
HAIL_CONTEXT_PATTERN = r"\b(?:стихийн\w+\s+бедств|опасн\w+\s+природн\w+\s+явлен)\w*"
_CONCEPTS = (_VEHICLE,) + tuple(re.compile(pattern) for pattern in (
    r"\b(?:угон|угна)\w*|\b(?:машин|автомобил)\w*\s+укра[лд]\w*"
    r"|\bукра[лд]\w*\s+(?:машин|автомобил)\w*",
    r"\b(?:угон|угна|укра[лд]|краж|похищ|хищен)\w*",
    r"\b(?:град|градин)\w*|\bледян\w+\s+осадк\w*|" + HAIL_CONTEXT_PATTERN,
    r"\b(?:износ|амортизац|старени)\w*",
    r"\b(?:ключ|брелок|брелк|сигнализац)\w*",
    r"\b(?:выплат|возмещ|компенсац)\w*",
    r"\b(?:покрыт|покрыва|страхов\w+\s+случа)\w*",
    r"\b(?:исключен|не\s+покрыва|отказ|не\s+возмещ)\w*",
    r"\b(?:лимит|предел|максимум|страхов\w+\s+сумм)\w*",
    r"\b(?:франшиз|собственн\w+\s+участи)\w*",
    r"\b(?:дтп|авари|столкновени)\w*",
    r"\b(?:срок|период|по\s+дат\w+|действи\w+\s+договор)\w*",
    r"\b(?:осмотр|диагностик|обследован)\w*",
    r"\b(?:врач|клиник|поликлиник|медицинск\w+\s+помощ)\w*",
    r"\b(?:операци|госпитализац|стационар)\w*",
    r"\b(?:узи|ультразвук)\w*",
    r"\b(?:аптек|лекарств|медикамент|препарат)\w*",
    r"\b(?:эвакуатор|эвакуац|буксиро)\w*",
    r"\b(?:ремонт|восстановлени|мастерск)\w*",
))
_WORDS = re.compile(r"[^\W_]+")
_DIMENSIONS = 512
_LEXICAL_START = len(_CONCEPTS)


def embed(text: str) -> list[float]:
    normalized = text.casefold().replace("ё", "е")
    vector = [0.0] * _DIMENSIONS
    for position, pattern in enumerate(_CONCEPTS):
        if pattern.search(normalized):
            # Общий объект риска слабее отличает фрагменты, чем само событие.
            vector[position] = 1.0 if pattern is _VEHICLE else 3.0

    words = set(_WORDS.findall(normalized))
    if not words:
        vector[-1] = 1.0
    else:
        # Длина отрывка не должна заглушать совпадение страхового понятия.
        weight = 1.0 / math.sqrt(len(words))
        for word in words:
            value = int.from_bytes(blake2b(word.encode(), digest_size=4).digest(), "big")
            bucket = _LEXICAL_START + value % (_DIMENSIONS - _LEXICAL_START - 1)
            vector[bucket] += weight
    scale = math.sqrt(sum(value * value for value in vector))
    return [value / scale for value in vector]
