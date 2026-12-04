"""Реестр полисов и редакций правил."""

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


def load_registry(path: Path) -> dict[str, RegisteredDocument]:
    return _REGISTRY.validate_json(path.read_bytes())


def load_document(root: Path, entry: RegisteredDocument) -> Policy:
    source = entry.source
    target = source if source.lower().startswith(("http://", "https://")) else root / source
    return read_policy_pdf(target)
