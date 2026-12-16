"""Проверка двух полных перечней рисков внутри одного полиса КАСКО."""

import re

from policy_analysis.clause_references import _CLAUSE_HEADING, extract_clause_fragments
from policy_analysis.retrieval import _quote
from .claim_basis import _REFERENCE, _SELECTION
from .gap_candidates import _CHANGE


_TITLE = re.compile(r"ключевой информационный документ\b", re.I)
_FIRST = re.compile(r"раздел I\.\s*что застраховано\?", re.I)
_SECOND = re.compile(r"раздел II\.\s*что не застраховано\?", re.I)
_SUMMARY = re.compile(
    r'[«"](?P<name>[^«»"]{1,80})[»"]\s*[-–—]\s*повреждение(?:, уничтожение)? '
    r'(?:транспортного средства(?: \(ТС\))?|ТС)'
    r'(?: и/или повреждение, уничтожение, утрата его отдельных частей, узлов и агрегатов, '
    r'установленных на ТС,)? в результате событий, указанных в п\.\s*(?:п\.\s*)?'
    r'(?P<number>\d+(?:\.\d+)+) Правил(?: страхования)?\.', re.I,
)
_OTHER = re.compile(
    r"\b(?:страховые риски|по риску|риски страхования|иные события|покрыва\w*|"
    r"опци\w*|дополнител\w* (?:застрах|соглаш|включ|предусмотр|защит|событи|пакет)\w*|"
    r"застрахован(?:о|а|ы)|распространя\w* на|расшир\w*|"
    r"угон\w*|хищени\w*|краж\w*|град(?:ом|а)?|пожар(?:а|ом)?|вандал\w*|"
    r"включ[её]н[аоы]?|допсоглашени\w*|также действует|дополнени\w* к полису)\b"
    r'|\b(?:риск|пакет)\s*[:–—-]?\s*[«"]', re.I,
)


def _text(fragment):
    return " ".join(fragment.text.split())


def closed_selection(policy, selection_quote):
    """Вернуть обе формулировки выбора. Связь с ДТП проверяет default_range_gap."""
    if not isinstance(selection_quote, dict) or not policy.pages:
        return []
    if any(page.page_number != i or not page.text.strip() for i, page in enumerate(policy.pages, 1)):
        return []
    fragments = policy.clause_fragments
    if fragments != extract_clause_fragments(policy.pages, policy.document_id):
        return []
    raw = selection_quote.get("quote")
    if not isinstance(raw, str) or not raw.endswith("."):
        return []
    reference = _REFERENCE.fullmatch(" ".join(raw.split()))
    if not reference:
        return []
    choices = [i for i, f in enumerate(fragments) if raw in f.text]
    titles = [i for i, f in enumerate(fragments) if _TITLE.match(_text(f))]
    summaries = [i for i, f in enumerate(fragments) if _FIRST.match(_text(f))]
    if len(choices) != 1 or len(titles) != 1 or len(summaries) != 1:
        return []
    first, title, last = choices[0], titles[0], summaries[0]
    if not first < title < last < len(fragments) - 1 or not _SECOND.match(_text(fragments[last + 1])):
        return []
    choice, summary = fragments[first], fragments[last]
    heading = _CLAUSE_HEADING.match(choice.text)
    if not heading or heading["labelled"] or not choice.source.clause_number:
        return []
    expected = {"role": "basis", **_quote(choice, policy, {"document_kind": "policy"}), "quote": raw}
    if expected != selection_quote or type(selection_quote["source"]["page"]) is not int:
        return []
    offset = choice.text.index(raw)
    selection = _SELECTION.fullmatch(" ".join(choice.text[heading.end():offset].split()))
    if not selection or selection["kind"].casefold() != "страховые риски":
        return []
    item = _SUMMARY.fullmatch(_FIRST.sub("", _text(summary), count=1).strip())
    if (not item or item["number"] != reference["number"] or len(summary.text) > 1024
            or not selection["name"].casefold() == reference["name"].casefold() == item["name"].casefold()):
        return []
    end = offset + len(raw)
    if end > 1024 or (choice.text[end:].strip() and not re.match(
            r"не являются страховыми случаями\b", " ".join(choice.text[end:].split()), re.I)):
        return []
    # Проверяем весь остаток, включая другие страницы и продолжения того же раздела.
    remainder = " ".join(
        _text(f) if i != first else " ".join(f.text[end:].split())
        for i, f in enumerate(fragments) if i not in (last, last + 1)
    )
    remainder += " " + _SECOND.sub("", _text(fragments[last + 1]), count=1)
    parent = reference["number"].rpartition(".")[0]
    if _CHANGE.search(remainder) or _OTHER.search(remainder) or re.search(
            r"(?<!\d)" + re.escape(parent) + r"\.\d+\b", remainder):
        return []
    return [
        {**expected, "quote": choice.text[:end]},
        {"role": "basis", **_quote(summary, policy, {"document_kind": "policy"})},
    ]
