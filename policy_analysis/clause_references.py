"""Разбиение текста без изменения цитат и номеров страниц."""

import re
from itertools import pairwise

from .models import ClauseFragment, PolicyPage, SourceReference

_TARGET_SIZE = 1000
_CLAUSE_HEADING = re.compile(
    r"^[^\S\r\n]*(?:"
    r"(?:пункт[^\S\r\n]+|п\.[^\S\r\n]*)(?P<labelled>[1-9][0-9]*(?:\.[0-9]+)*)[.)]?"
    r"|(?P<hierarchical>[1-9][0-9]*(?:\.[0-9]+)+)[.)]?"
    r"|(?P<single>[1-9][0-9]*)[.)]"
    r")(?:[^\S\r\n]+|[^\S\r\n]*\r?\n[^\S\r\n]*)(?=\S)",
    re.IGNORECASE | re.MULTILINE,
)
_LINE = re.compile(r"(?m)^[^\r\n]+")
_PARAGRAPH_BREAK = re.compile(r"\r?\n[^\S\r\n]*\r?\n")
_SENTENCE_BREAK = re.compile(r"(?<=[.!?…])\s+(?=[А-ЯЁA-Z«])")
_WHITESPACE = re.compile(r"\s+")


def _split_long(text: str):
    while len(text) > _TARGET_SIZE:
        window = text[:_TARGET_SIZE + 2]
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
        paragraph_starts = {0} | {match.end() for match in _PARAGRAPH_BREAK.finditer(page.text)}
        starts: dict[int, str | None] = {
            line.start(): None for line in _LINE.finditer(page.text)
            if _is_heading(line[0], line.start() in paragraph_starts)
        }
        for label in _CLAUSE_HEADING.finditer(page.text):
            starts[label.start()] = label["labelled"] or label["hierarchical"] or label["single"]

        boundaries = sorted({0, len(page.text), *starts})
        for start, end in pairwise(boundaries):
            text = page.text[start:end].strip()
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

            paragraphs = [paragraph.strip() for paragraph in _PARAGRAPH_BREAK.split(text)]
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
