"""Локальное извлечение явных исключений с дословными основаниями."""

from dataclasses import replace
from hashlib import sha256
import re

from policy_analysis.retrieval import _quote
from .claim_basis import _REFERENCE, _SELECTION, _body
from .kasko_selection import closed_selection
from .card_sources import _PERSONAL_DATA, _PRIVATE


_NEGATIVE = re.compile(
    r"\b(?:не (?:явля(?:ется|ются)|призна[её]тся|признаются) страхов\w+ (?:рисками и страхов\w+ )?случа\w+"
    r"|страховщик не (?:возмещает|покрывает|оплачивает)"
    r"|(?:страхование|страховое покрытие|действие полиса) не распространяется на"
    r"|из (?:страхового )?покрытия исключа(?:ется|ются)"
    r"|страхов\w+ случа\w+ не явля(?:ется|ются)"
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


_OVERVIEW = re.compile(
    r"(?:какие (?:есть )?(?:страховые )?исключения|какие исключения есть|есть ли исключения"
    r"|(?:покажи(?:те)?|перечисли(?:те)?|назови(?:те)?) (?:все )?исключения"
    r"|исключения|что (?:страховка )?не покрывает(?:ся)?|что не входит в покрытие)"
    r"(?: (?:по|в) (?:моему |этом |данному )?(?:полис[уе]|договор[уе]|правилах|правилам))?[.!?]*",
    re.I,
)


def is_exclusion_overview(question):
    return bool(_OVERVIEW.fullmatch(" ".join(question.split())))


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


def _sentences(raw):
    # Точка в ссылке «(кроме п.1.3. Программы)» не заканчивает предложение.
    start = 0
    for match in _SENTENCE.finditer(raw):
        prefix = raw[start:match.start()]
        if prefix.count("(") <= prefix.count(")"):
            yield prefix
            start = match.end()
    yield raw[start:]


def _items(fragment, ancestors):
    raw = _FOOTNOTE.split(fragment.text, maxsplit=1)[0].strip()
    if not raw:
        return
    # Маркирование действует до конца списка. Вводное отрицание остаётся отдельной цитатой.
    markers = [m.start(1) for m in _MARKER.finditer(raw)]
    if ancestors and _BULLET.match(raw):
        markers.insert(0, 0)
    if markers:
        before = raw[:markers[0]].strip()
        head = _SENTENCE.split(before)[-1]
        if (not head and ancestors) or (head.endswith(":") and (_NEGATIVE.search(_text(head)) or ancestors)):
            intro = (*ancestors, replace(fragment, text=head)) if head else ancestors
            for start, end in zip(markers, markers[1:] + [len(raw)]):
                raw_item = raw[start:end].strip()
                item, *tail = _sentences(raw_item) if end == len(raw) else [raw_item]
                yield (*intro, replace(fragment, text=item))
                for sentence in tail:
                    if _NEGATIVE.search(_text(sentence)):
                        yield (replace(fragment, text=sentence),)
            return
    if ancestors:
        # Не отбрасываем последующую оговорку к нумерованному подпункту.
        yield (*ancestors, replace(fragment, text=raw))
        return
    for sentence in _sentences(raw):
        if _NEGATIVE.search(_text(sentence)):
            yield (replace(fragment, text=sentence),)


def _records(document, kind):
    heads = {}
    seen = set()
    continuation = None
    for part in _blocks(document):
        page = part.source.page_number
        if part.text.strip() == str(page) and not part.source.clause_number:
            continue
        number = part.source.clause_number
        if number:
            heads = {n: path for n, path in heads.items() if number.startswith(n + ".")}
        parent = heads.get(number.rpartition(".")[0], ()) if number else ()
        if continuation and not number:
            previous_page, marker, path = continuation
            if page == previous_page + 1 and part.text.lstrip().startswith(marker):
                parent = path
        continuation = None
        if number and part.text.endswith(":") and (parent or _NEGATIVE.search(_text(part.text))):
            heads[number] = (*parent, part)
            continue
        for path in _items(part, parent):
            last = path[-1].text
            marker = _BULLET.match(last)
            if marker and last.endswith(";") and len(path) > 1 and _FOOTNOTE.split(
                    part.text, maxsplit=1)[0].rstrip().endswith(last):
                continuation = page, marker.group().strip(), path[:-1]
            if ((last.count("(") > last.count(")") and not last.endswith(";"))
                    or not last.endswith((".", ";", "!")) or _POINTER.search(_text(last))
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


def _sole_risk(policy):
    for fragment in policy.clause_fragments:
        selection = _SELECTION.match(_body(fragment))
        if not selection:
            continue
        raw = re.search(r'По\s+риску\s+[^.!?]+?в\s+п\.\s*\d+(?:\.\d+)+\s+Правил(?:\s+страхования)?\.',
                        fragment.text, re.I)
        if raw and _REFERENCE.fullmatch(_text(raw.group())):
            citation = {"role": "basis", **_quote(fragment, policy, {"document_kind": "policy"}),
                        "quote": raw.group()}
            if closed_selection(policy, citation):
                return selection["name"].casefold()
    return None


_NAMED_RISK = re.compile(r'^(?:\d+(?:\.\d+)*\.? )?при страховании по риску [«"]([^»"]+)[»"](?= не )', re.I)
_GENERIC = re.compile(r"^(?:в соответствии с настоящими правилами страхования |по настоящему полису \(договору\) также )?"
                      r"не явля(?:ется|ются) страхов\w+ (?:рисками и страховыми )?случа\w+:? ")


def _condition(row):
    parts = [_BULLET.sub("", _NUMBER.sub("", _text(c["quote"])), count=1).casefold() for c in row["citations"]]
    text = _GENERIC.sub("", " ".join(parts)).rstrip(".;")
    text = re.sub(r"(?<=[а-яё])- (?=[а-яё])", "", text)
    return re.sub(r"^убыток, вызванный: ", "убыток, вызванный ", text).replace("и (или)", "или")


def extract_exclusions(policy, rules=None):
    """Перечислить положения документов без вывода об их применимости к событию."""
    selected = _sole_risk(policy) if rules is not None else None
    unique = {}
    for document, kind in ((policy, "policy"), (rules, "rules")):
        if document is None:
            continue
        for row in _records(document, kind):
            risk = _NAMED_RISK.search(row["text"])
            if kind == "rules" and selected and risk and risk[1].casefold() != selected:
                continue
            unique.setdefault(_condition(row), row)
    return list(unique.values())


_PAYMENT_LIMIT = re.compile(
    r"\b(?:страховщик освобождается от (?:обязанности (?:по )?)?выплат(?:ы|е|ить)"
    r"|страховщик(?:у)? (?:вправе|имеет право|право) отказать в (?:страховой )?выплате"
    r"|страховые выплаты (?:по нему )?не производятся)\b", re.I,
)


def _payment_limits(document, kind):
    """Сохраняем условие целиком, включая оговорки и ссылки на обязанности сторон."""
    for part in _blocks(document):
        text = _text(part.text)
        if not _PAYMENT_LIMIT.search(text):
            continue
        if not part.source.clause_number:
            # На странице с продолжением пункта заголовок и соседние абзацы не нужны.
            body = re.split(r"(?m)^\s*\d{1,4}\s*$", part.text, maxsplit=1)[-1]
            for sentence in _sentences(body):
                if _PAYMENT_LIMIT.search(_text(sentence)):
                    part = replace(part, text=sentence.strip())
                    text = _text(part.text)
                    break
            else:
                continue
        if (len(part.text) > 1600 or not text.endswith((".", ";", "!"))
                or text.count("(") != text.count(")") or _PERSONAL_DATA.search(part.text)
                or _PRIVATE.search(_ABBR.sub("", text))
                or (_POINTER.search(text) and not re.search(r"\b(?:если|вследствие|при условии)\b", text, re.I))):
            continue
        yield {"text": text, "citations": [{"role": "basis", **_quote(part, document, {"document_kind": kind})}]}


def exclusion_overview(policy, rules, *, source_heading, notice=""):
    """Build the overview from direct PDF excerpts, without inferring the outcome of an event."""
    rows = extract_exclusions(policy, rules)
    limits = {}
    seen = {row["text"] for row in rows}
    for document, kind in ((policy, "policy"), (rules, "rules")):
        if document is not None:
            for row in _payment_limits(document, kind):
                if row["text"] not in seen:
                    limits.setdefault(row["text"], row)
    if not rows and not limits:
        message = "В доступных документах не нашёл явных исключений или оснований для отказа в выплате. Это не означает, что покрыты все случаи."
        if notice:
            message += " " + notice
        return {"status": "insufficient_evidence", "verdict": None, "message": message, "exclusion_sources": []}

    sections = ["В документах найдены следующие исключения." if rows else
                "Явных исключений из покрытия не нашёл. В договоре есть условия, при которых выплату могут уменьшить или в ней отказать."]
    if notice:
        sections.append(notice)
    citations = []
    exclusion_sources = []
    for kind, heading, items in (
        ("policy", source_heading, rows),
        ("rules", "В связанных правилах", rows),
        ("policy", source_heading + " · ограничения выплаты", limits.values()),
        ("rules", "В связанных правилах · ограничения выплаты", limits.values()),
    ):
        lines = []
        for row in items:
            if row["citations"][0]["source"]["document_kind"] != kind:
                continue
            lines.append("- " + row["text"])
            source_indices = []
            for citation in row["citations"]:
                if citation not in citations:
                    citations.append(citation)
                source_indices.append(citations.index(citation))
            exclusion_sources.append(source_indices)
        if lines:
            sections.append(heading + "\n" + "\n".join(lines))
    return {"status": "answered", "verdict": None, "message": "\n\n".join(sections),
            "citations": citations, "exclusion_sources": exclusion_sources}
