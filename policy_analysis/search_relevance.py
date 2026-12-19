"""Проверка текстовых оснований для результатов векторного поиска."""

import re
from dataclasses import dataclass

_WORDS = re.compile(r"[^\W_]+")
_SKIP = set("""
что где когда почему зачем какие какой какая как можно нужно ли при для или это если
после без чтобы мне меня мой моя мою мои чем куда сколько делать надо будет кто
какую каких про есть входит расскажите найти покажи
""".split())
_CONTEXT = set("""
страхование страхования страховка страховку страховки страховой страховая страховые страхового страховых страхованию
полис полиса полису договор договора договору правила правилам правилах осаго каско дмс
автомобиль автомобиля автомобиле автомобильный машину машины машина
покрывает покрывается предусмотрены предусмотрено полисе
""".split())

# Понятия для проверки цитаты уже, чем группы близости в векторном индексе.
_GROUPS = (
    r"угон\w*|угна\w*|украл\w*|краж\w*|хищен\w*|похищ\w*",
    r"франшиз\w*|собственное участие",
    r"госпитализ\w*|стационар\w*",
    r"узи|ультразвук\w*",
    r"лекарств\w*|медикамент\w*|препарат\w*",
    r"выплат\w*|возмещ\w*|компенсац\w*",
    r"ремонт\w*|восстановлени\w*",
    r"дтп|авари[яиюей]\w*|дорожно[- ]транспортн\w* происшеств\w*",
    r"эвакуац\w*|эвакуатор\w*|буксир\w*",
    r"исключени\w*|отказ\w*|не покрыва\w*|не возмеща\w*",
    r"лимит\w*|предельн\w* размер\w*",
    r"обращаться|обратиться|обратитесь|заявить|сообщить|уведомить|известить",
    r"получить|получени\w*|получа\w*",
    r"вернуть|возврат\w*|возвращ\w*",
    r"износ\w*|амортизац\w*",
)
_SYNONYMS = tuple(re.compile(r"\b(?:" + expr + r")\b") for expr in _GROUPS)

# Узкие запросы требуют предмета вопроса даже при совпадении общих слов.
# Подстроки помогают Chroma найти формулировку вне ближайших векторов.
_FOCUS = (
    (r"\b(?:вернуть|возврат\w*) (?:страховк\w*|(?:страхов\w+ )?(?:преми\w*|взнос\w*))",
     r"\b(?:возврат|возвращ|вернуть)[^.;]{0,80}\b(?:преми|взнос)|"
     r"\b(?:преми|взнос)[^.;]{0,80}\b(?:возвращ|возврат)",
     ("возврат", "Возврат", "возвращ")),
    (r"\bне (?:покрыва|возмеща)", r"\b(?:исключени|не (?:покрыва|возмеща|явля[ею]тся страховым))",
     ("исключени", "Исключени", "не покрыва", "не возмеща")),
    (r"\bевро[ -]?протокол|\bбез (?:вызова |участия )?(?:полици|гибдд|гаи)\w*",
     r"\bевро[ -]?протокол|\bбез (?:(?:участия|вызова) (?:уполномоченных (?:на то )?)?(?:сотрудников )?)?(?:полици|гибдд|гаи)",
     ("без участ", "без вызова", "без поли", "европротокол", "Европротокол")),
    (r"\b(?:о?стекл|стекол)", r"\b(?:о?стекл|стекол)", ("стекл", "стёкл", "стекол")),
    (r"\b(?:зуб|стомат)", r"\b(?:зуб|стомат)", ("зуб", "стомат", "Стомат")),
    (r"\bна дом[у]?\b", r"\bна дому?\b", ("на дом", "На дом")),
    (r"\bград(?:а|ом|ин\w*)?\b",
     r"\bград(?:а|ом|ин\w*)?\b|стихийн\w+ бедств|опасн\w+ природн\w+ явлен",
     ("град", "Град", "стихийн")),
)


_COMPANION = re.compile(
    r"(?:вернуть|возврат\w*|преми\w*|взнос\w*|евро|протокол|дтп|европротокол\w*|полици\w*|гибдд|гаи|оформ\w*|участи\w*|сотрудник\w*"
    r"|о?стекл\w*|стекол|лобово\w*|боково\w*|замен\w*|ремонт\w*|разби\w*|трещин\w*"
    r"|зуб\w*|стомат\w*|леч\w*|выз\w*|врач\w*|терапевт\w*|дом[у]?|помощ\w*|услуг\w*"
    r"|град\w*|поврежден\w*|ущерб\w*|возмеща\w*|риски|случаи|покрыва\w*)"
)


def normalize(text):
    return re.sub(r"(?<=[а-я])[-‑]\s+(?=[а-я])", "", " ".join(text.lower().replace("ё", "е").split()))


def _stem(word):
    return re.sub(r"(?:ами|ями|ого|ому|ыми|его|ой|ая|ые|ом|ам|ах|ов|ия|ие|ию|ии|ий|а|ы|у|е|и|я|ю|ь)$", "", word)


def _word_pattern(word):
    for pattern in _SYNONYMS:
        if pattern.fullmatch(word):
            return pattern
    # Склонения длинных слов. Короткие слова ищем целиком.
    stem = _stem(word)
    if len(stem) >= 4 and word.isalpha():
        return re.compile(r"\b" + stem + r"[а-я]{0,3}\b")
    return re.compile(r"\b" + word + r"\b")


@dataclass(frozen=True)
class Evidence:
    terms: tuple
    focus: tuple
    hints: tuple
    focused_query: bool

    def coverage(self, passage):
        text = normalize(passage)
        if self.focus and not all(pattern.search(text) for pattern in self.focus):
            return 0
        count = sum(bool(pattern.search(text)) for pattern in self.terms)
        if self.focus and self.focused_query:
            return (1 + count) / (1 + len(self.terms))
        if not count or (len(self.terms) >= 2 and count < 2):
            return 0
        return count / len(self.terms)


def evidence_for(query):
    text = normalize(query)
    words = {w for w in _WORDS.findall(text) if len(w) >= 3 and w not in _SKIP}
    terms = tuple(dict.fromkeys(_word_pattern(w) for w in sorted(words - _CONTEXT or words)))
    focus, hints = [], []
    if len(terms) <= 5:
        for trigger, pattern, fragments in _FOCUS:
            if re.search(trigger, text):
                focus.append(re.compile(pattern))
                hints.extend(fragments)
    if not hints and 1 <= len(terms) <= 4:
        # Поиск по двум самым длинным основам дополняет векторную выборку.
        stems = {_stem(w) for w in words - _CONTEXT if w.isalpha()}
        for stem in sorted(stems, key=lambda w: (-len(w), w))[:2]:
            if 5 <= len(stem) <= 32:
                hints.extend((stem, stem.capitalize()))
    # Сопутствующие слова в обычных вопросах можно опустить в самой цитате.
    # Если запрос содержит другие понятия, одного совпадения темы мало.
    focused_query = all(_COMPANION.fullmatch(w) for w in words - _CONTEXT)
    return Evidence(terms, tuple(focus), tuple(hints), focused_query)
