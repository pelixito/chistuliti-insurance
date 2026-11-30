"""Привязка нумерованных пунктов к фрагментам страниц."""

import re
from itertools import pairwise

from .models import ClauseFragment, PolicyPage, SourceReference

_CLAUSE_HEADING = re.compile(
    r"^[^\S\r\n]*(?:"
    r"(?:пункт[^\S\r\n]+|п\.[^\S\r\n]*)(?P<labelled>[1-9][0-9]*(?:\.[0-9]+)*)[.)]?"
    r"|(?P<hierarchical>[1-9][0-9]*(?:\.[0-9]+)+)[.)]?"
    r"|(?P<single>[1-9][0-9]*)[.)]"
    r")[^\S\r\n]+(?=\S)",
    re.IGNORECASE | re.MULTILINE,
)


def extract_clause_fragments(
    pages: tuple[PolicyPage, ...], document_id: str
) -> tuple[ClauseFragment, ...]:
    fragments: list[ClauseFragment] = []
    active_number: str | None = None
    for page in pages:
        starts = [(0, active_number)]
        for heading in _CLAUSE_HEADING.finditer(page.text):
            active_number = (
                heading["labelled"] or heading["hierarchical"] or heading["single"]
            )
            starts.append((heading.start(), active_number))

        for (start, clause_number), (end, _) in pairwise(
            [*starts, (len(page.text), None)]
        ):
            fragment = page.text[start:end].strip()
            if clause_number is None or not fragment:
                continue

            fragments.append(
                ClauseFragment(
                    text=fragment,
                    source=SourceReference(
                        document_id=document_id,
                        page_number=page.page_number,
                        clause_number=clause_number,
                    ),
                )
            )

    return tuple(fragments)
