"""Модели JSON для полиса, извлечённых условий и вердикта."""

from typing import Annotated, Literal

from pydantic import ConfigDict, Field, StringConstraints
from pydantic.dataclasses import dataclass

_CONFIG = ConfigDict(strict=True, extra="forbid")
DocumentId = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
PageNumber = Annotated[int, Field(ge=1)]
ClauseNumber = Annotated[str, StringConstraints(pattern=r"^[1-9][0-9]*(\.[0-9]+)*$")]
NonBlankText = Annotated[str, StringConstraints(pattern=r"\S")]


@dataclass(config=_CONFIG, frozen=True)
class SourceReference:
    document_id: DocumentId
    page_number: PageNumber
    clause_number: ClauseNumber | None


@dataclass(config=_CONFIG, frozen=True)
class PolicyPage:
    page_number: PageNumber
    text: str


@dataclass(config=_CONFIG, frozen=True)
class ClauseFragment:
    text: NonBlankText
    source: SourceReference
    section_id: Annotated[int, Field(ge=1)] | None = None


@dataclass(config=_CONFIG, frozen=True)
class Policy:
    document_id: DocumentId
    source: NonBlankText
    pages: tuple[PolicyPage, ...]
    clause_fragments: tuple[ClauseFragment, ...] = ()
    source_url: NonBlankText | None = None


@dataclass(config=_CONFIG, frozen=True)
class Clause:
    kind: Literal["coverage", "limit", "exclusion"]
    quote: NonBlankText
    source: SourceReference
    limit: Annotated[int, Field(ge=0)] | None = None


@dataclass(config=_CONFIG, frozen=True)
class Verdict:
    outcome: Literal["выплата", "отказ"]
    reason: NonBlankText
    quote: NonBlankText
    source: SourceReference


@dataclass(config=_CONFIG, frozen=True)
class PolicyAnalysis:
    policy: Policy
    clauses: tuple[Clause, ...]
    verdict: Verdict | None
