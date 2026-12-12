"""Реестр полисов и редакций правил."""

import re
from datetime import date
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, TypeAdapter

from .models import ClauseNumber, DocumentId, NonBlankText, Policy
from .pdf_ingestion import read_policy_pdf


class RegisteredDocument(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    source: NonBlankText
    source_url: HttpUrl | None = None
    insurer: NonBlankText
    insurance_type: Literal["kasko", "osago", "dms"]
    kind: Literal["policy", "rules"]
    edition: NonBlankText
    sha256: DocumentId | None = None
    rules: tuple[NonBlankText, ...] = ()
    overrides: dict[NonBlankText, tuple[ClauseNumber, ...]] = Field(default_factory=dict)


_REGISTRY = TypeAdapter(dict[NonBlankText, RegisteredDocument])
_RULE_NAME = (r"правил(?:а|ами|ам)?\s+(?:страхования\s+)?"
              r"(?:транспортных\s+средств\s+|каско\s+|осаго\s+|дмс\s+)?")
_EDITION = re.compile(
    rf"\b(?:редакци[яию]\s*[:№]?\s*(?:от\s+)?|{_RULE_NAME}от\s+)"
    r"(\d{4}-\d{2}-\d{2}|\d+(?:\.\d+)*)\b(?![.-]\d)", re.IGNORECASE,
)
_RULES_REFERENCE = re.compile(
    r"\b(?:применяются\s+правила|в\s+соответствии\s+с\s+правилами|согласно\s+правилам"
    rf"|{_RULE_NAME}(?:в\s+)?(?:редакци[ия]|от\s+\d+)"
    r"|частью\s+договора\s+являются\s+правила)\b",
    re.IGNORECASE,
)
_RULES_TITLE = re.compile(r"(?m)^[ \t]*(?:(?:учебные|общие|типовые)\s+)?правила\b", re.IGNORECASE)
# В PDF учебных правил редакция задана в реестре пилота. Сверяем содержимое по SHA-256.
_PILOT_RULES = {"1320570d65b37e1a4afa240b4e97dbbf9a1d8407f1af9bf0bd87ca3aada7aec8": "1"}


def load_registry(path: Path) -> dict[str, RegisteredDocument]:
    return _REGISTRY.validate_json(path.read_bytes())


def load_document(root: Path, entry: RegisteredDocument) -> Policy:
    source = entry.source
    target = source if source.lower().startswith(("http://", "https://")) else root / source
    return read_policy_pdf(target)


def _editions(text: str) -> set[str]:
    result = set()
    for value in _EDITION.findall(text):
        if re.fullmatch(r"\d{1,2}\.\d{1,2}\.\d{4}", value):
            day, month, year = map(int, value.split("."))
            try:
                value = date(year, month, day).isoformat()
            except ValueError:
                return set()
        result.add(value)
    return result


def rule_reference(policy: Policy) -> tuple[bool, str | None]:
    editions = set()
    for part in policy.clause_fragments:
        reference = _RULES_REFERENCE.search(part.text)
        if reference:
            found = _editions(part.text[reference.start():])
            if not found:
                return True, None
            editions.update(found)
    return bool(editions), next(iter(editions)) if len(editions) == 1 else None


def matches_rule_edition(rules: Policy, edition: str, policy: Policy | None = None) -> bool:
    if rules.document_id in _PILOT_RULES:
        return _PILOT_RULES[rules.document_id] == edition
    title = rules.pages[0].text[:1000]
    products = set(re.findall(r"\b(?:каско|осаго|дмс)\b", title.casefold()))
    if policy is not None:
        heading = policy.pages[0].text[:1000]
        expected = set(re.findall(r"\b(?:каско|осаго|дмс)\b", heading.casefold())) or {"каско"}
        if products and not products & expected:
            return False
        insurer = r"(?im)^\s*страховщик\s*:\s*([^\n]+)"
        left, right = re.search(insurer, heading), re.search(insurer, title)
        if left and right and left[1].strip().casefold() != right[1].strip().casefold():
            return False
    return bool(_RULES_TITLE.search(title) and _editions(title) == {edition})
