"""Локальное извлечение явных исключений с дословными основаниями."""

from dataclasses import replace
from hashlib import sha256
import re

from policy_analysis.retrieval import _quote
from .card_sources import _PERSONAL_DATA, _PRIVATE


_NEGATIVE = re.compile(
    r"\b(?:не (?:явля(?:ется|ются)|призна[её]тся|признаются) страхов\w+ (?:рисками и страхов\w+ )?случа\w+"
    r"|не относ(?:ится|ятся) к страховому риску|не подлеж(?:ит|ат) возмещению"
    r"|не (?:возмеща|покрыва|оплачива|оказыва)(?:ется|ются)"
    r"|программа дмс не включает (?:следующие )?(?:медицинские )?услуги"
    r"|страховщик (?:отказывает в страховой выплате|освобождается от обязанности организовывать))\b", re.I,
)
_POINTER = re.compile(
    r"\b(?:перечислен|предусмотрен|указан|определен|содержатс)\w* (?:в )?(?:пп?\.|пунк\w* |раздел\w* )"
    r"|\b(?:см\.|согласно п\.)\s*\d|^указанные события\b", re.I,
)
_NUMBER = re.compile(r"^\d+(?:\.\d+)*[.)]?\s+")
_BULLET = re.compile(r"(?<!\S)(?:[\uf02d•●]|[-–—](?=\s)|[а-яa-z]\))\s+")
_MARKER = re.compile(r"(?<=[:;.])\s+(" + _BULLET.pattern + ")")
_SENTENCE = re.compile(r"(?<=[.!?])\s+(?!(?:Кроме|Однако|За исключением|Данное исключение)\b)(?=[А-ЯЁ])")
_FOOTNOTE = re.compile(r"(?m)^\s*\d+\s+(?=[А-ЯЁ])")
_ABBR = re.compile(r"\b(?:в т\.\s*ч\.|и т\.\s*п\.|в п\.\s*п\.)")


def _text(raw):
    return " ".join(re.sub(r"(?<=[а-яё])-\s*\n\s*(?=[а-яё])", "", raw, flags=re.I).split())


def _blocks(document):
    """Склеить части пункта только при наличии исходного текста на одной странице."""
    pending = None
    for part in document.clause_fragments:
        page = part.source.page_number
        if not 1 <= page <= len(document.pages) or part.source.document_id != document.document_id:
            continue
        raw = document.pages[page - 1].text
        if part.text not in raw:
            continue
        if pending and part.section_id and part.section_id == pending.section_id and pending.source == part.source:
            start = raw.find(pending.text)
            left = start + len(pending.text)
            right = raw.find(part.text, left)
            if right >= left and not raw[left:right].strip():
                pending = replace(pending, text=raw[start:right + len(part.text)])
                continue
        if pending:
            yield pending
        pending = part
    if pending:
        yield pending


def _items(fragment, ancestors):
    raw = _FOOTNOTE.split(fragment.text, maxsplit=1)[0].strip()
    if not raw:
        return
    # Маркирование действует до конца списка. Вводное отрицание остаётся отдельной цитатой.
    markers = [m.start(1) for m in _MARKER.finditer(raw)]
    if markers:
        before = raw[:markers[0]].strip()
        head = _SENTENCE.split(before)[-1]
        if head.endswith(":") and (_NEGATIVE.search(_text(head)) or ancestors):
            intro = (*ancestors, replace(fragment, text=head))
            for start, end in zip(markers, markers[1:] + [len(raw)]):
                raw_item = raw[start:end].strip()
                item, *tail = _SENTENCE.split(raw_item) if end == len(raw) else [raw_item]
                yield (*intro, replace(fragment, text=item))
                for sentence in tail:
                    if _NEGATIVE.search(_text(sentence)):
                        yield (replace(fragment, text=sentence),)
            return
    if ancestors:
        # Не отбрасываем последующую оговорку к нумерованному подпункту.
        yield (*ancestors, replace(fragment, text=raw))
        return
    for sentence in _SENTENCE.split(raw):
        if _NEGATIVE.search(_text(sentence)):
            yield (replace(fragment, text=sentence),)


def _records(document, kind):
    heads = {}
    seen = set()
    for part in _blocks(document):
        number = part.source.clause_number
        if number:
            heads = {n: path for n, path in heads.items() if number.startswith(n + ".")}
        parent = heads.get(number.rpartition(".")[0], ()) if number else ()
        if number and part.text.endswith(":") and (parent or _NEGATIVE.search(_text(part.text))):
            heads[number] = (*parent, part)
            continue
        for path in _items(part, parent):
            last = path[-1].text
            if (not last.endswith((".", ";", "!")) or _POINTER.search(_text(last))
                    or any(len(f.text) > 1600 or _PERSONAL_DATA.search(f.text)
                           or _PRIVATE.search(_ABBR.sub("", _text(f.text))) for f in path)):
                continue
            text = " ".join(_text(f.text) for f in path)
            key = " ".join(_BULLET.sub("", _NUMBER.sub("", _text(f.text))).casefold() for f in path)
            if key in seen:
                continue
            seen.add(key)
            identity = f"{kind}:{document.document_id}:{number}:{key}"
            yield {"id": sha256(identity.encode()).hexdigest()[:20], "text": text,
                   "citations": [{"role": "basis" if i == 0 else "continuation",
                                  **_quote(f, document, {"document_kind": kind})}
                                 for i, f in enumerate(path)]}


def extract_exclusions(policy, rules=None):
    """Перечислить положения документов без вывода об их применимости к событию."""
    rows = list(_records(policy, "policy"))
    if rules is not None:
        rows.extend(_records(rules, "rules"))
    return rows
