"""Реестр полисов и редакций правил."""

import re
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, TypeAdapter

from .models import ClauseNumber, NonBlankText, Policy
from .pdf_ingestion import read_policy_pdf


class RegisteredDocument(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    source: NonBlankText
    source_url: HttpUrl | None = None
    insurer: NonBlankText
    insurance_type: Literal["kasko", "osago", "dms"]
    kind: Literal["policy", "rules"]
    edition: NonBlankText
    rules: tuple[NonBlankText, ...] = ()
    overrides: dict[NonBlankText, tuple[ClauseNumber, ...]] = Field(default_factory=dict)


_REGISTRY = TypeAdapter(dict[NonBlankText, RegisteredDocument])
_EDITION = re.compile(r"\bредакци[яию]\s+(?:№\s*)?(\d+(?:\.\d+)*)\b", re.IGNORECASE)
_RULES_REFERENCE = re.compile(
    r"\b(?:применяются\s+правила|в\s+соответствии\s+с\s+правилами|согласно\s+правилам"
    r"|правил(?:а|ами|ам)?\s+редакции)\b",
    re.IGNORECASE,
)
_RULES_TITLE = re.compile(r"(?m)^[ \t]*(?:(?:учебные|общие|типовые)\s+)?правила[^\S\r\n]+(?P<title>[^\r\n]+)", re.IGNORECASE)
_INSURER = r"\b(?:ООО|СПАО|САО|ПАО|АО|ОАО|ЗАО)\s*[«\"](?P<insurer>[^»\"\r\n]+)[»\"]"
_NAMED_RULES = re.compile(
    rf"\bправил(?:а|ам|ами)\s+(?P<title>[^.?!«»\"]{{1,120}}?)\s+{_INSURER}\s*,?\s*редакци[яию]\b",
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
    return read_policy_pdf(target)


_PUBLIC_RULES_HEADING = re.compile(r"(?m)^[ \t]*ПРАВИЛА\s+(?:(?:ДОБРОВОЛЬНОГО\s+)?СТРАХОВАНИЯ|КАСКО|ОСАГО|ДМС)\b")


def is_rules_document(document: Policy) -> bool:
    first_text = next((page.text for page in document.pages if page.text.strip()), "")
    return bool(_PUBLIC_RULES_HEADING.search(first_text[:1500]))


def rule_reference(policy: Policy) -> tuple[bool, str | None]:
    references = [part.text for part in policy.clause_fragments if _RULES_REFERENCE.search(part.text)]
    editions = {edition for text in references for edition in _EDITION.findall(text)}
    return bool(references), next(iter(editions)) if len(editions) == 1 else None


def _normalized(text: str) -> str:
    return " ".join(text.casefold().replace("ё", "е").split())


def matches_policy_rules(policy: Policy, rules: Policy, edition: str) -> bool:
    if rules.document_id == _PILOT_RULES:
        return policy.document_id == _PILOT_POLICY and edition == "1"
    references = {
        (_normalized(match["title"]), _normalized(match["insurer"]))
        for part in policy.clause_fragments
        if _RULES_REFERENCE.search(part.text)
        for match in _NAMED_RULES.finditer(part.text)
    }
    if len(references) != 1:
        return False
    (title, insurer), = references
    first_page = rules.pages[0].text[:1000]
    heading = _RULES_TITLE.search(first_page)
    if not heading or set(_EDITION.findall(first_page)) != {edition}:
        return False
    heading_title = heading["title"]
    details = re.search(rf"{_INSURER}|\bредакция\b", heading_title, re.IGNORECASE)
    if details:
        heading_title = heading_title[:details.start()].rstrip(" ,")
    insurers = {_normalized(match["insurer"]) for match in re.finditer(_INSURER, first_page, re.IGNORECASE)}
    return _normalized(heading_title) == title and insurers == {insurer}
