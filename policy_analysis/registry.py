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
    r"|правил(?:а|ами|ам)?\s+(?:страхования\s+)?редакции|частью\s+договора\s+являются\s+правила)\b",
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


def rule_reference(policy: Policy) -> tuple[bool, str | None]:
    references = [part.text for part in policy.clause_fragments if _RULES_REFERENCE.search(part.text)]
    editions = {edition for text in references for edition in _EDITION.findall(text)}
    return bool(references), next(iter(editions)) if len(editions) == 1 else None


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
    return bool(_RULES_TITLE.search(title) and set(_EDITION.findall(title)) == {edition})
