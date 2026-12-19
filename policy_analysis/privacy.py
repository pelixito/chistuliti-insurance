"""Локальная маскировка текста. Таблица замен живёт только в памяти одного запроса."""

import argparse
import json
import re
import secrets
from pathlib import Path


_PERSONAL_DATA = re.compile(
    r"(?<![\w.+-])(?P<email>[\w.+%-]{1,64}@[\w-]+(?:\.[\w-]+)+)"
    r"|(?<!\w)(?P<phone>(?:\+7|8)[ \u00a0-]*(?:\(\d{3}\)|\d{3})[ \u00a0-]*"
    r"\d{3}[ \u00a0-]*\d{2}[ \u00a0-]*\d{2})(?!\w|[ \u00a0]*(?:₽|руб|р\.|RUB))"
    r"|\bпаспорт(?:а)?(?: РФ)?[ :№-]*(?:серия[ :]*?)?"
    r"(?P<passport>\d{2}[ \u00a0]?\d{2}[ ,\u00a0]*(?:номер|№|N)?[ :\u00a0]*\d{6})(?!\w)"
    r"|\b(?:VIN|ВИН)(?:[- ]код)?[ :№-]*(?P<vin>[A-HJ-NPR-Z0-9]{17})(?!\w)",
    re.IGNORECASE,
)


# У имён важен регистр. Метки полей распознаём независимо от регистра.
_NON_NAME = (r"(?!(?i:ИНН|КПП|СНИЛС|ОГРН|БИК|ПАСПОРТ|ВИН|VIN|ФИО|ТС|Адрес|Телефон|Дата|Полис|Страхователь|Застрахованн(?:ый|ая|ое|ые|ого|ой|ых)|"
            r"Имя|Фамилия|Отчество|Водитель|Собственник|Выгодоприобретатель|Организация|Страховщик|ООО|АО|ПАО|ИП)\b)")
_COMPANY_WORD = rf"{_NON_NAME}[А-ЯЁA-Z][\w.-]+"
_WORD = rf"{_NON_NAME}[А-ЯЁ][а-яёА-ЯЁ]{{1,39}}(?:-[А-ЯЁ][а-яёА-ЯЁ]{{1,39}})?"
_INITIALS = r"[А-ЯЁ]\.\s?[А-ЯЁ]\."
_SURNAME = r"[А-ЯЁ][а-яёА-ЯЁ]{1,35}(?i:ова?|ева?|ёва?|ина?|ына?|ский|ская|цкий|цкая|енко|ян)"
_PATRONYMIC = r"[А-ЯЁ][а-яёА-ЯЁ]{1,35}(?i:вич|вна|ична|ич)"
_ORG = (r"(?i:ООО|АО|ПАО|ОАО|ЗАО|САО|СПАО|САОЗТ|АОЗТ|НКО|ГУП|МУП|"
        r"общество с ограниченной ответственностью|(?:публичное )?акционерное общество)")
_FIELDS = re.compile(
    rf'\b(?:{_ORG}\b\s*(?:(?i:СК|СГ)\s+)?|(?i:организация|наименование организации|страховщик)'
    rf'[ \t]*:\s*(?!{_ORG}\b))(?P<company>«[^»]{{1,160}}»|"[^"]{{1,160}}"|“[^”]{{1,160}}”|'
    rf'„[^“]{{1,160}}“|{_COMPANY_WORD}(?:[ \t]+{_COMPANY_WORD}){{0,3}})'
    rf"|\b(?i:Ф\.?И\.?О\.?|страхователь|выгодоприобретатель|собственник|водитель|ИП|"
    rf"фамилия|имя|отчество|в лице|директор|застрахованное лицо|застрахованный|застрахованная)\b[\s:.-]+(?!{_ORG}\b|ИП\b)"
    rf"(?P<person>{_INITIALS}\s*{_WORD}\b|{_WORD}\s+{_INITIALS}|{_WORD}(?:\s+{_WORD}){{0,2}}\b)"
    rf"|\b(?P<name>{_INITIALS}\s*{_WORD}\b|{_WORD}\s*{_INITIALS}|"
    rf"{_WORD}\s+{_WORD}\s+{_PATRONYMIC}\b|{_WORD}\s+{_PATRONYMIC}\s+{_WORD}\b|"
    rf"{_SURNAME}\s+{_WORD}\b|{_WORD}\s+{_SURNAME}\b)"
    r"|\b(?i:ИНН|КПП|ОГРН(?:ИП)?|БИК|р/с|к/с|расч[её]тный сч[её]т)[\s:№-]*(?P<tax>\d{9,20})\b"
    r"|\b(?P<snils>\d{3}-\d{3}-\d{3}[ -]\d{2})\b"
    r"|\b(?i:СНИЛС)[\s:№-]*(?P<pension>\d{11})\b"
    r"|\b(?i:дата рождения|д\.р\.)[\s:-]*(?P<birth>\d{1,2}[./-]\d{1,2}[./-]\d{4})\b"
    r"|\b(?i:(?:юридический |почтовый )?адрес(?: регистрации| проживания| страхователя)?)"
    r"(?:[ \t]*[:–-]\s*|\s+(?=\d|г\.|ул\.))(?P<address>[^\n\r;|]{3,200})"
    r"|\b(?P<plate>(?i:[авекмнорстух])\s?\d{3}\s?(?i:[авекмнорстух]{2})\s?\d{2,3})\b"
)


def _transform_message(text, transform):
    # Обрабатываем значения отдельно, чтобы кавычки и переносы в цитатах
    # экранировались ровно один раз, в том числе при ответе JSON на обычный текст.
    if text.lstrip().startswith(("{", "[")):
        try:
            data = json.loads(text)
        except ValueError:
            pass
        else:
            def visit(value):
                if isinstance(value, dict):
                    return {transform(key): visit(item) for key, item in value.items()}
                if isinstance(value, list):
                    return [visit(item) for item in value]
                return transform(value) if isinstance(value, str) else value

            return json.dumps(visit(data), ensure_ascii=False)
    return transform(text)


def sensitive_parts(text, extra=None):
    """Единая разметка для предпросмотра и запроса. Пересечения скрываем целиком."""
    spans = []
    for pattern in (_FIELDS, _PERSONAL_DATA):
        for match in pattern.finditer(text):
            spans.append((*match.span(match.lastgroup), match.lastgroup))
    if extra:
        spans.extend(extra(text))
    end = 0
    start = 0
    kind = None
    for left, right, label in sorted(spans, key=lambda span: span[0]):
        if left < end:
            end = max(end, right)
            continue
        if kind:
            yield text[start:end], kind
        if end < left:
            yield text[end:left], None
        start, end, kind = left, right, label
    if kind:
        yield text[start:end], kind
    if end < len(text):
        yield text[end:], None


def protected_matches(values):
    """Индекс текущего запроса без записи личных данных в глобальный кеш re."""
    root = {}
    for value, label in values.items():
        key = " ".join(value.split())
        if not key:
            continue
        node = root
        for char in key:
            node = node.setdefault(char.lower(), {})
        node[None] = label

    def matches(text):
        # Между словами PDF может быть один пробел в цитате и несколько на странице.
        for start, char in enumerate(text):
            node = root.get(char.lower())
            if not node:
                continue
            end = start + 1
            while node:
                if None in node:
                    yield start, end, node[None]
                if end == len(text):
                    break
                char = text[end]
                end += 1
                if char.isspace():
                    char = " "
                    while end < len(text) and text[end].isspace():
                        end += 1
                node = node.get(char.lower())

    return matches if root else None


class Redactor:
    def __init__(self, extra=None):
        self._prefix = secrets.token_hex(6)
        self._tokens = {}
        self._originals = {}
        self._extra = extra

    def _replace(self, value, kind):
        if value not in self._tokens:
            token = f"[{self._prefix}_{kind}_{len(self._tokens)}]"
            self._tokens[value] = token
            self._originals[token] = value
        return self._tokens[value]

    def mask(self, text):
        return "".join(self._replace(value, kind) if kind else value
                       for value, kind in sensitive_parts(text, self._extra))

    def mask_message(self, text):
        return _transform_message(text, self.mask)

    def restore_message(self, text):
        if not self._tokens:
            return text

        def restore(value):
            return re.sub(rf"\[{self._prefix}_[a-z]+_\d+\]",
                          lambda m: self._originals.get(m[0], m[0]), value)

        return _transform_message(text, restore)


def main():
    parser = argparse.ArgumentParser(description="Вывести текст локального PDF или TXT с заменами.")
    parser.add_argument("file", type=Path)
    path = parser.parse_args().file
    if path.suffix.lower() == ".pdf":
        from .pdf_ingestion import PdfInputError, read_policy_pdf_bytes
        try:
            with path.open("rb") as stream:
                policy = read_policy_pdf_bytes(stream.read(32 * 1024 * 1024 + 1), path.name)
        except PdfInputError as error:
            parser.error(str(error))
        pages = [page.text for page in policy.pages]
    elif path.suffix.lower() == ".txt":
        pages = [path.read_text(encoding="utf-8-sig")]
    else:
        parser.error("Нужен PDF или TXT в UTF-8.")
    redactor = Redactor()
    for page in pages:
        print(redactor.mask(page))


if __name__ == "__main__":
    main()
