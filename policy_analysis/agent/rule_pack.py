"""Локальные связи полисов с проверенными копиями публичных правил."""

import logging
from dataclasses import replace
from hashlib import sha256
from typing import Literal

from pydantic import BaseModel, ConfigDict, TypeAdapter

from policy_analysis.models import DocumentId, Policy
from policy_analysis.paths import STATE_ROOT
from policy_analysis.pdf_ingestion import read_policy_pdf_bytes

ROOT = STATE_ROOT / ".data" / "verified-rules"
MAX_BYTES = 25 * 1024 * 1024
LOG = logging.getLogger(__name__)


class RuleLink(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    product: Literal["kasko", "dms", "osago"]
    name: str
    digest: DocumentId
    copies: tuple[DocumentId, ...] = ()

    def accepts(self, digest):
        return digest == self.digest or digest in self.copies

    @property
    def url(self):
        return f"/api/verified-rules/{self.digest}.pdf"

    def read_verified(self) -> bytes | None:
        try:
            with (ROOT / (self.digest + ".pdf")).open("rb") as stream:
                data = stream.read(MAX_BYTES + 1)
            if len(data) <= MAX_BYTES and sha256(data).hexdigest() == self.digest:
                return data
        except OSError as error:
            LOG.warning("Локальная копия правил недоступна: %s", type(error).__name__)
        return None

    def load(self) -> Policy | None:
        data = self.read_verified()
        if not data:
            return None
        try:
            document = read_policy_pdf_bytes(data, self.name)
            return replace(document, source_url=self.url)
        except ValueError as error:
            LOG.warning("Не удалось прочитать правила: %s", type(error).__name__)
            return None


LINKS = TypeAdapter(dict[DocumentId, RuleLink])


def local_links() -> dict[str, RuleLink]:
    try:
        return LINKS.validate_json((ROOT / "links.json").read_bytes())
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as error:
        LOG.warning("Не удалось прочитать реестр правил: %s", type(error).__name__)
        return {}


def known_rules_copy(document_id):
    return any(link.accepts(document_id) for link in local_links().values())
