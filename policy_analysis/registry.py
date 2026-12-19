"""Реестр полисов и редакций правил."""

import re
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, TypeAdapter

from .models import ClauseNumber, DocumentId, NonBlankText, Policy
from .pdf_ingestion import read_policy_pdf


class RegisteredDocument(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    source: NonBlankText
    source_url: HttpUrl | None = None
    insurer: NonBlankText
    insurance_type: Literal["kasko", "osago", "dms"]
    kind: Literal["policy", "rules", "tariffs"]
    edition: NonBlankText
    # Интервал, подтверждённый источником, включительно. Дата утверждения его не заменяет.
    effective_from: NonBlankText | None = None
    verified_through: NonBlankText | None = None
    rules_title: NonBlankText | None = None
    reference_number: NonBlankText | None = None
    sha256: DocumentId | None = None
    rules: tuple[NonBlankText, ...] = ()
    overrides: dict[NonBlankText, tuple[ClauseNumber, ...]] = Field(default_factory=dict)


_REGISTRY = TypeAdapter(dict[NonBlankText, RegisteredDocument])
_MONTHS = {name: i for i, name in enumerate(
    "января февраля марта апреля мая июня июля августа сентября октября ноября декабря".split(), 1
)}
_DATE = (r"(?:\d{4}-\d{2}-\d{2}|\d{1,2}\.\d{1,2}\.\d{4}|"
         r"[«\"]?\s*\d{1,2}\s*[»\"]?\s+(?:" + "|".join(_MONTHS) + r")\s+\d{4})")
_VERSION = rf"(?:{_DATE}|\d+(?:\.\d+)*)"
_REGULATOR = r"положени(?:е|я|ем|ю|и)\s+банка\s+россии"
_REGULATION = re.compile(
    rf"\b{_REGULATOR}\s+от\s+({_DATE})\s*(?:года|г\.?)?\s*№\s*(\d+\s*[-‐‑–—]\s*[а-яё])\b",
    re.I,
)
_RULE_NAME = r"правил(?:а|ами|ам|ах)?\b"
# Name and approval details can span lines; do not run into another sentence.
_RULE_DATE = rf"\b{_RULE_NAME}(?:(?![.!?;]\s|\bдоговор[а-я]*\s).){{0,160}}?\bот\s+"
_EDITION = re.compile(
    rf"\bредакци(?:я|и|ю|ей)\s*[:№]?\s*(?:от\s+)?({_VERSION})(?![\w]|[.-]\d)"
    rf"|{_RULE_DATE}({_DATE})(?![\w]|[.-]\d)", re.IGNORECASE | re.DOTALL,
)
_RULES_REFERENCE = re.compile(
    r"\b(?:применяются\s+правила|в\s+соответствии\s+с\s+правилами|согласно\s+правилам"
    r"|(?:на\s+(?:условиях|основании)|по)\s+правил(?:ам|ах)?\s+страхования"
    rf"|{_RULE_NAME}(?:(?![.!?;]\s).){{0,160}}?\b(?:редакци[ия]|от\s+[«\"\d])"
    rf"|частью\s+договора\s+являются\s+правила|{_REGULATOR})",
    re.IGNORECASE | re.DOTALL,
)
_RULES_TITLE = re.compile(r"(?m)^[ \t]*(?:(?:учебные|общие|типовые)\s+)?правила\b", re.IGNORECASE)
_APPROVAL_DATE = re.compile(
    rf"\bутвержд[её]н[а-яё]*(?:(?![.!?;]\s).){{0,200}}?\bот\s+({_DATE})(?![\w]|[.-]\d)",
    re.I | re.DOTALL,
)
_EFFECTIVE_DATE = re.compile(
    rf"\b(?:подлежат\s+применению|действуют)\s+с\s+({_DATE})(?![\w]|[.-]\d)", re.I,
)
# В PDF учебных правил редакция задана в реестре пилота. Сверяем содержимое по SHA-256.
_PILOT_RULES = {"1320570d65b37e1a4afa240b4e97dbbf9a1d8407f1af9bf0bd87ca3aada7aec8": "1"}


def load_registry(path: Path) -> dict[str, RegisteredDocument]:
    return _REGISTRY.validate_json(path.read_bytes())


_CORPUS_PATH = re.compile(
    r"/pelixito/chistuliti-insurance/[0-9a-f]{40}/((?:kasko|osago|dms)/[\w-]+\.pdf)"
)


def load_document(
    root: Path, entry: RegisteredDocument, *, documents_root: Path | None = None,
) -> Policy:
    source = entry.source
    if documents_root is not None:
        url = urlsplit(source)
        match = _CORPUS_PATH.fullmatch(url.path)
        if url.scheme == "https" and url.netloc == "raw.githubusercontent.com" and match:
            if entry.sha256 is None:
                raise ValueError("Локальная копия публичных правил требует SHA-256 в реестре.")
            document = read_policy_pdf(documents_root / match[1])
            if document.document_id != entry.sha256:
                raise ValueError("Контрольная сумма PDF не совпадает с реестром.")
            return replace(document, source_url=source)
    target = source if source.lower().startswith(("http://", "https://")) else root / source
    document = read_policy_pdf(target)
    if entry.sha256 is not None and document.document_id != entry.sha256:
        raise ValueError("Контрольная сумма PDF не совпадает с реестром.")
    return document


def normalize_insurer(name: str) -> str:
    """Сравнивать официальные формы одного имени без нечёткого совпадения."""
    name = re.sub(r'["«»„“”]', " ", name.casefold())
    name = re.sub(r"[‐‑‒–—]", "-", name)
    name = " ".join(name.split()).rstrip(". ")
    name = re.sub(r"^(?:спао|пао|ао|ооо|сао)\s+", "", name)
    name = re.sub(r"^(?:ск|страховая компания)\s+", "", name)
    name = re.sub(r"\s*-\s*", "-", name)
    aliases = {
        "страховое общество газовой промышленности": "согаз",
        "согаз жизнь": "согаз-жизнь",
    }
    return aliases.get(name, name)


_PRODUCTS = {
    "kasko": re.compile(
        r"\bкаско\b|страховани[ея]\s+(?:автомобил\w+|средств\s+наземного\s+транспорта|транспортных\s+средств)",
        re.I,
    ),
    "dms": re.compile(r"\bдмс\b|добровольн\w+\s+(?:комплексн\w+\s+)?медицинск\w+\s+страховани\w*", re.I),
    "osago": re.compile(r"\bосаго\b|обязательн\w+\s+страховани\w+\s+гражданск\w+\s+ответственност\w*", re.I),
}
_PRODUCT_LINE = re.compile(
    r"^(?:страховой\s+полис|полис|вид страхования|страховой продукт|продукт|"
    r"договор\s+(?:добровольного|обязательного|страхования)|правила)\b", re.I,
)
_LEGAL = r"(?:спао|пао|ао|ооо|сао)"
_INSURER = re.compile(
    rf"^страховщик(?:\s+в\s+образце)?(?:\s*[:：–—-]\s*|\s+(?={_LEGAL}\b|[«\"]))(?P<name>.+)$",
    re.I,
)
_COMPANY_HEADER = re.compile(rf"^{_LEGAL}\s*(?:ск\s*)?[«\"][^\r\n]+[»\"]\.?$", re.I)
_OTHER_FIELD = re.compile(r"\s+(?:страхователь|выгодоприобретатель|инн|огрн|адрес|лицензия)\b", re.I)


def document_identity(document: Policy) -> tuple[set[str], set[str]]:
    """Extract explicit product and company identities, preserving conflicts."""
    products = set()
    header_products = set()
    insurers = set()
    header_insurers = set()
    for i, page in enumerate(document.pages):
        lines = [" ".join(line.split()) for line in page.text.splitlines() if line.strip()]
        if i == 0:
            header = " ".join(page.text[:1200].split())
            header_products.update(key for key, pattern in _PRODUCTS.items() if pattern.search(header))
        for position, line in enumerate(lines):
            if _PRODUCT_LINE.match(line) or any(pattern.fullmatch(line) for pattern in _PRODUCTS.values()):
                found = {key for key, pattern in _PRODUCTS.items() if pattern.search(line)}
                if not found and position < 25:
                    title = " ".join(lines[position:position + 2])
                    found = {key for key, pattern in _PRODUCTS.items() if pattern.search(title)}
                products.update(found)
            if offer := re.search(r'полисом-офертой\s+ООО\s+«([^»]+)»,\s+именуемое в дальнейшем страховщик', line, re.I):
                insurers.add(normalize_insurer(offer[1]))
            match = _INSURER.fullmatch(line)
            if match:
                name = _OTHER_FIELD.split(match["name"], maxsplit=1)[0].rstrip(" .;")
                insurers.add(normalize_insurer(name))
            elif re.fullmatch(r"страховщик\s*[:：–—-]?", line, re.I) and position + 1 < len(lines):
                name = lines[position + 1]
                if _COMPANY_HEADER.fullmatch(name):
                    insurers.add(normalize_insurer(name))
            elif i == 0 and position < 25 and _COMPANY_HEADER.fullmatch(line):
                header_insurers.add(normalize_insurer(line))
    return products or header_products, insurers or header_insurers


def _normalize_edition(value: str) -> str:
    value = value.strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return date.fromisoformat(value).isoformat()
    if re.fullmatch(r"\d{1,2}\.\d{1,2}\.\d{4}", value):
        day, month, year = map(int, value.split("."))
        return date(year, month, day).isoformat()
    if match := re.fullmatch(r'[«"]?\s*(\d{1,2})\s*[»"]?\s+([а-я]+)\s+(\d{4})', value, re.I):
        return date(int(match[3]), _MONTHS[match[2].casefold()], int(match[1])).isoformat()
    return value


def regulation_references(text: str) -> set[tuple[str, str]]:
    references = set()
    for edition, number in _REGULATION.findall(text):
        try:
            date_value = _normalize_edition(edition)
        except ValueError:
            continue
        number = re.sub(r"\s*[-‐‑–—]\s*", "-", number).upper()
        references.add((date_value, number))
    return references


def _editions(text: str) -> set[str]:
    try:
        editions = {_normalize_edition(left or right) for left, right in _EDITION.findall(text)}
        return editions | {edition for edition, _ in regulation_references(text)}
    except ValueError:
        return set()


def rule_reference(policy: Policy) -> tuple[bool, str | None]:
    editions = set()
    groups = {}
    required = False
    for index, part in enumerate(policy.clause_fragments, 1):
        groups.setdefault(part.section_id or -index, []).append(part.text)
    for parts in groups.values():
        text = "\n".join(parts)
        if reference := _RULES_REFERENCE.search(text):
            required = True
            found = _editions(text[reference.start():])
            if not found:
                return True, None
            editions.update(found)
    return required, next(iter(editions)) if len(editions) == 1 else None


def matches_rule_edition(rules: Policy, edition: str, policy: Policy | None = None) -> bool:
    title = rules.pages[0].text[:1000]
    products, insurers = document_identity(rules)
    if policy is not None:
        expected, expected_insurers = document_identity(policy)
        if (expected or products) and products != (expected or {"kasko"}):
            return False
        if (insurers or expected_insurers) and (
            len(insurers) != 1 or insurers != expected_insurers
        ):
            return False
    if rules.document_id in _PILOT_RULES:
        return _PILOT_RULES[rules.document_id] == edition
    try:
        versions = _editions(title)
        if not versions:
            dates = _EFFECTIVE_DATE.findall(title) or _APPROVAL_DATE.findall(title)
            versions = {_normalize_edition(value) for value in dates}
        return bool(_RULES_TITLE.search(title) and versions == {_normalize_edition(edition)})
    except ValueError:
        return False
