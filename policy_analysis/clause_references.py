"""Разбиение текста без изменения цитат и номеров страниц."""

import re
from itertools import pairwise

from .models import ClauseFragment, PolicyPage, SourceReference

_TARGET_SIZE = 1000
_CLAUSE_HEADING = re.compile(
    r"^[^\S\r\n]*(?:"
    r"(?:пункт[^\S\r\n]+|п\.[^\S\r\n]*|статья[^\S\r\n]+|ст\.[^\S\r\n]*)"
    r"(?P<labelled>[1-9][0-9]*(?:\.[0-9]+)*)[.)]?"
    r"|(?P<hierarchical>[1-9][0-9]*(?:\.[0-9]+)+)[.)]?"
    r"|(?P<single>[1-9][0-9]*)[.)]"
    r")(?:[^\S\r\n]+|[^\S\r\n]*\r?\n[^\S\r\n]*)(?=\S)",
    re.IGNORECASE | re.MULTILINE,
)
_LINE = re.compile(r"(?m)^[^\r\n]+")
_PARAGRAPH_BREAK = re.compile(r"\r?\n[^\S\r\n]*\r?\n")
_SENTENCE_BREAK = re.compile(r"(?<=[.!?…])\s+(?=[А-ЯЁA-Z«])")
_WHITESPACE = re.compile(r"\s+")
_TABLE_GAP = re.compile(r"(?<=\S) {5,}(?=\S)")
_DATE_NUMBER = re.compile(r"\d{1,2}\.\d{1,2}\.\d{4}")
_DEFAULT_RANGE = re.compile(
    r'^[^\S\r\n]*если договором страхования (?:прямо )?не предусмотрено иное,\s+'
    r'договор страхования\s+по риску\s+[«"][^»"]{1,80}[»"]\s+считается заключ[её]нным\s+'
    r'в отношении событий,\s+предусмотренных п\.\s*п\.\s*\d+(?:\.\d+)+\s*[-–—]\s*\d+(?:\.\d+)+',
    re.I | re.M,
)


def table_ranges(text: str) -> list[tuple[int, int]]:
    """Найти группы строк с короткой первой колонкой и общей второй колонкой."""
    ranges = []
    rows = []
    column = None
    offset = 0
    for line in text.splitlines(keepends=True):
        gap = _TABLE_GAP.search(line)
        label = line[:gap.start()].strip() if gap else ""
        value = line[gap.end():].strip() if gap else ""
        is_row = bool(label and value and len(label) <= 50 and len(label.split()) <= 6
                      and (label[0].isupper() or label[0].isdigit() or value[0].isdigit()))
        if line.strip():
            if not is_row or (column is not None and abs(gap.end() - column) > 3):
                if len(rows) >= 3:
                    ranges.append((rows[0][0], rows[-1][1]))
                rows = []
                column = None
            if is_row:
                if column is None:
                    column = gap.end()
                rows.append((offset, offset + len(line)))
        offset += len(line)
    if len(rows) >= 3:
        ranges.append((rows[0][0], rows[-1][1]))
    return ranges


def _split_long(text: str):
    while len(text) > _TARGET_SIZE:
        window = text[:_TARGET_SIZE + 2]
        # Keep aligned table rows intact whenever they fit within the limit.
        boundary = list(re.finditer(r"\n", window)) if table_ranges(window) else []
        if not boundary:
            boundary = list(_SENTENCE_BREAK.finditer(window))
        if not boundary:
            boundary = list(_WHITESPACE.finditer(window))
        size = boundary[-1].start() if boundary else _TARGET_SIZE
        yield text[:size].rstrip()
        text = text[size:].lstrip()
    if text:
        yield text


def _is_heading(line: str, paragraph_start: bool) -> bool:
    line = line.strip()
    return 0 < len(line) <= 100 and (
        line.isupper()
        or (paragraph_start and line[0].isupper() and line.endswith(":") and len(line.split()) <= 8)
    )


def _continues(previous: list[tuple[int, str]], page: int, text: str) -> bool:
    return bool(previous and previous[-1][0] < page and text[0].islower()
                and not previous[-1][1].endswith((".", "!", "?", "…")))


def extract_clause_fragments(
    pages: tuple[PolicyPage, ...], document_id: str
) -> tuple[ClauseFragment, ...]:
    """Сохранить фрагменты по страницам и связать части одного раздела."""
    sections: list[tuple[str | None, list[tuple[int, str]]]] = []
    for page in pages:
        if not page.text.strip():
            continue
        tables = table_ranges(page.text)
        def in_table(offset):
            return any(start <= offset < end for start, end in tables)
        paragraph_starts = {0} | {match.end() for match in _PARAGRAPH_BREAK.finditer(page.text)}
        starts: dict[int, str | None] = {
            line.start(): None for line in _LINE.finditer(page.text)
            if not in_table(line.start()) and _is_heading(line[0], line.start() in paragraph_starts)
        }
        numbered_bodies = set()
        for label in _CLAUSE_HEADING.finditer(page.text):
            number = label["labelled"] or label["hierarchical"] or label["single"]
            if _DATE_NUMBER.fullmatch(number) or (in_table(label.start()) and label["single"]):
                continue
            starts[label.start()] = number
            numbered_bodies.add(label.end())

        # Общая оговорка о диапазоне рисков может идти сразу после последнего
        # подпункта. Сохраняем номер, если он вынесен на отдельную строку.
        for match in _DEFAULT_RANGE.finditer(page.text):
            body_start = match.start() + len(match[0]) - len(match[0].lstrip())
            if body_start not in numbered_bodies and not in_table(match.start()):
                starts[match.start()] = None

        boundaries = sorted({0, len(page.text), *starts})
        for start, end in pairwise(boundaries):
            raw = page.text[start:end]
            text = raw.strip()
            if not text:
                continue
            if start in starts:
                sections.append((starts[start], []))
            elif not sections:
                sections.append((None, []))

            number, pieces = sections[-1]
            if number is not None:
                if start in starts or (start == 0 and _continues(pieces, page.page_number, text)):
                    pieces.append((page.page_number, text))
                    continue
                pieces = []
                sections.append((None, pieces))

            paragraphs = []
            left = 0
            for match in _PARAGRAPH_BREAK.finditer(raw):
                if in_table(start + match.start()) and in_table(start + match.end()):
                    continue
                paragraphs.append(raw[left:match.start()].strip())
                left = match.end()
            paragraphs.append(raw[left:].strip())
            for index, paragraph in enumerate(filter(None, paragraphs)):
                continued = (
                    index == 0 and start == 0 and _continues(pieces, page.page_number, paragraph)
                )
                if pieces and not continued:
                    pieces = []
                    sections.append((None, pieces))
                pieces.append((page.page_number, paragraph))

    fragments = []
    for section_id, (number, pieces) in enumerate(sections, 1):
        chunks = [(page, chunk) for page, text in pieces for chunk in _split_long(text)]
        for page, chunk in chunks:
            fragments.append(ClauseFragment(
                text=chunk,
                source=SourceReference(document_id, page, number),
                section_id=section_id if len(chunks) > 1 else None,
            ))
    return tuple(fragments)
