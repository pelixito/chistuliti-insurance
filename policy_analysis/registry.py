"""Реестр полисов и редакций правил."""

import re
from dataclasses import replace
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, TypeAdapter, ValidationError

from .models import ClauseNumber, NonBlankText, Policy
from .paths import PROJECT_ROOT
from .pdf_ingestion import PdfInputError, read_policy_pdf


class RegisteredDocument(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    source: NonBlankText
    source_url: HttpUrl | None = None
    insurer: NonBlankText
    insurer_aliases: tuple[NonBlankText, ...] = ()
    insurance_type: Literal["kasko", "osago", "dms"]
    kind: Literal["policy", "rules"]
    edition: NonBlankText
    title: NonBlankText | None = None
    sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    rules: tuple[NonBlankText, ...] = ()
    overrides: dict[NonBlankText, tuple[ClauseNumber, ...]] = Field(default_factory=dict)


_REGISTRY = TypeAdapter(dict[NonBlankText, RegisteredDocument])
PUBLIC_RULES_REGISTRY = PROJECT_ROOT / "examples" / "public-rules" / "registry.json"
_MONTHS = dict(zip(
    "января февраля марта апреля мая июня июля августа сентября октября ноября декабря".split(),
    range(1, 13),
))
_DATE_EDITION = rf"(?:\d{{4}}-\d{{2}}-\d{{2}}|\d{{2}}\.\d{{2}}\.\d{{4}}|\d{{1,2}}\s+(?:{'|'.join(_MONTHS)})\s+\d{{4}})"
_VERSION = rf"(?:{_DATE_EDITION}|\d+(?:\.\d+)*)"
_EDITION = re.compile(rf"\bредакци[яию]\s+(?:(?:от|№)\s*)?({_VERSION})\b", re.IGNORECASE)
_REFERENCE_PREFIX = (
    r"(?:применяются|в\s+соответствии\s+с|согласно|на\s+основании|на\s+условиях)"
    r"\s+(?:(?:пункт(?:ом|а)?|пп?\.)\s*\d+(?:\.\d+)*\s+)?"
)
_RULES_WORD = r"правил(?:а|ами|ам|ах)?"
_RULES_REFERENCE = re.compile(
    rf"\b(?:{_REFERENCE_PREFIX}[«\"]?\s*{_RULES_WORD}|{_RULES_WORD}\s+редакции)\b", re.IGNORECASE,
)
_RULES_TITLE = re.compile(r"(?m)^[ \t]*(?:(?:учебные|общие|типовые)\s+)?правила[^\S\r\n]+(?P<title>[^\r\n]+)", re.IGNORECASE)
_INSURER = r"\b(?:ООО|СПАО|САО|ПАО|АО|ОАО|ЗАО)\s*[«\"](?P<insurer>[^»\"\r\n]+)[»\"]"
_NAMED_RULES = re.compile(
    rf"\b{_REFERENCE_PREFIX}[«\"]?\s*{_RULES_WORD}\s+[«\"]?(?P<title>[^.?!;:«\"]{{1,120}}?)[»\"]?[\s,]+"
    rf"(?:{_INSURER}[\s,]+)?"
    rf"(?:в\s+)?(?:редакци[яию]\s+(?:(?:от|№)\s*)?(?P<version>{_VERSION})"
    rf"|от\s+(?P<date>{_DATE_EDITION}))\b",
    re.IGNORECASE,
)
# Учебные документы не указывают страховщика. Известную пару связываем по содержимому обоих PDF.
_PILOT_POLICY = "3ba3329754b17d24846aaec62bc20132262ba79db5ac28a04f0640e85ce3df81"
_PILOT_RULES = "1320570d65b37e1a4afa240b4e97dbbf9a1d8407f1af9bf0bd87ca3aada7aec8"



def load_registry(path: Path) -> dict[str, RegisteredDocument]:
    return _REGISTRY.validate_json(path.read_bytes())


def load_document(root: Path, entry: RegisteredDocument) -> Policy:
    source = entry.source
    target = source if source.lower().startswith(("http://", "https://")) else root / source
    document = read_policy_pdf(target)
    if entry.sha256 and document.document_id != entry.sha256:
        raise PdfInputError("PDF отличается от версии, зафиксированной в реестре.")
    if not document.source_url and entry.source_url:
        document = replace(document, source_url=str(entry.source_url))
    return document


@lru_cache(maxsize=8)
def _read_pinned_rules(source: str, expected_hash: str) -> Policy:
    document = read_policy_pdf(source)
    if document.document_id != expected_hash:
        raise PdfInputError("PDF отличается от версии, зафиксированной в реестре.")
    return document


_PUBLIC_RULES_HEADING = re.compile(r"(?m)^[ \t]*ПРАВИЛА\s+(?:(?:ДОБРОВОЛЬНОГО\s+)?СТРАХОВАНИЯ|КАСКО|ОСАГО|ДМС)\b")


def is_rules_document(document: Policy) -> bool:
    first_text = next((page.text for page in document.pages if page.text.strip()), "")
    return bool(_PUBLIC_RULES_HEADING.search(first_text[:1500]))


def _reference_texts(policy: Policy):
    return [part.text for part in policy.clause_fragments if _RULES_REFERENCE.search(part.text)]


def _edition_id(value: str) -> str:
    if re.fullmatch(r"\d{2}\.\d{2}\.\d{4}", value):
        day, month, year = value.split(".")
        return f"{year}-{month}-{day}"
    if re.fullmatch(r"\d{1,2}\s+[а-я]+\s+\d{4}", value, re.IGNORECASE):
        day, month, year = value.casefold().split()
        if number := _MONTHS.get(month):
            return f"{year}-{number:02d}-{int(day):02d}"
    return value


def _named_references(policy: Policy):
    first_text = next((page.text for page in policy.pages if page.text.strip()), "")
    header_insurers = {_normalized(match["insurer"]) for match in re.finditer(
        rf"\bстраховщик\s*[:—–-]?\s*{_INSURER}", first_text[:1800], re.IGNORECASE
    )}
    references = set()
    for page in policy.pages:
        text = " ".join(page.text.split())
        for match in _NAMED_RULES.finditer(text):
            named_insurer = match["insurer"]
            possible_insurers = {_normalized(named_insurer)} if named_insurer else header_insurers
            if len(possible_insurers) == 1:
                version = match["version"] or match["date"]
                references.add((_normalized(match["title"]), next(iter(possible_insurers)), _edition_id(version)))
    return references


def rule_reference(policy: Policy) -> tuple[bool, str | None]:
    references = _reference_texts(policy)
    editions = {_edition_id(edition) for text in references for edition in _EDITION.findall(text)}
    named_references = _named_references(policy)
    editions.update(edition for _, _, edition in named_references)
    return bool(references or named_references), next(iter(editions)) if len(editions) == 1 else None


def _normalized(text: str) -> str:
    return " ".join(text.casefold().replace("ё", "е").split())


def matches_policy_rules(policy: Policy, rules: Policy, edition: str) -> bool:
    if rules.document_id == _PILOT_RULES:
        return policy.document_id == _PILOT_POLICY and edition == "1"
    registered = _matching_registry_entry(policy, edition, PUBLIC_RULES_REGISTRY)
    if registered is not None and rules.document_id == registered.sha256:
        return True
    references = {(title, insurer) for title, insurer, version in _named_references(policy) if version == edition}
    if len(references) != 1:
        return False
    (title, insurer), = references
    first_page = rules.pages[0].text[:1000]
    heading = _RULES_TITLE.search(first_page)
    if not heading or {_edition_id(value) for value in _EDITION.findall(first_page)} != {edition}:
        return False
    heading_title = heading["title"]
    details = re.search(rf"{_INSURER}|\bредакция\b", heading_title, re.IGNORECASE)
    if details:
        heading_title = heading_title[:details.start()].rstrip(" ,")
    insurers = {_normalized(match["insurer"]) for match in re.finditer(_INSURER, first_page, re.IGNORECASE)}
    return _normalized(heading_title) == title and insurers == {insurer}



def _matching_registry_entry(policy: Policy, edition: str, registry_path: Path) -> RegisteredDocument | None:
    references = _named_references(policy)
    if len(references) != 1:
        return None
    reference, = references
    if reference[2] != edition:
        return None
    try:
        entries = load_registry(registry_path)
    except (OSError, ValidationError):
        return None
    title, insurer, version = reference
    matches = [entry for entry in entries.values()
               if entry.kind == "rules" and entry.title and entry.sha256
               and _normalized(entry.title) == title and _edition_id(entry.edition) == version
               and insurer in {_normalized(name) for name in (entry.insurer, *entry.insurer_aliases)}]
    return matches[0] if len(matches) == 1 else None


def find_registered_rules(policy: Policy, edition: str, registry_path: Path | None = None) -> Policy | None:
    registry_path = registry_path if registry_path is not None else PUBLIC_RULES_REGISTRY
    entry = _matching_registry_entry(policy, edition, registry_path)
    if entry is None:
        return None
    try:
        if entry.source.lower().startswith("https://"):
            return _read_pinned_rules(entry.source, entry.sha256)
        if "://" not in entry.source:
            return load_document(registry_path.parent, entry)
    except PdfInputError:
        return None
    return None
