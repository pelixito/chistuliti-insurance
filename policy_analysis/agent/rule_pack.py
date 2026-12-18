"""Локальные связи полисов с проверенными копиями публичных правил."""

import logging
import re
from dataclasses import replace
from hashlib import sha256
from typing import Literal

from pydantic import BaseModel, ConfigDict, TypeAdapter

from policy_analysis.models import DocumentId, Policy
from policy_analysis.paths import STATE_ROOT
from policy_analysis.pdf_ingestion import read_policy_pdf_bytes
from policy_analysis.registry import document_identity

ROOT = STATE_ROOT / ".data" / "verified-rules"
MAX_BYTES = 25 * 1024 * 1024
LOG = logging.getLogger(__name__)


class RuleLink(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    product: Literal["kasko", "dms", "osago"]
    name: str
    digest: DocumentId
    copies: tuple[DocumentId, ...] = ()
    insurer: str = ""
    reference: str = ""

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


_APPLICATION = re.compile(
    r"\b(?:на условиях|на основании|в соответствии с|согласно|применяются)\s*[«\"]?"
    r"(?=правил(?:а|ами|ам)?\b)"
)
_CONFLICT = re.compile(
    r"\b(?:не\s+(?:применя\w*|действу\w*|заключ\w*|на условиях|на основании|в соответствии)|"
    r"вместо|утративш\w*|редакци\w*|в отступление от правил)\b"
)
_CONDITIONAL = re.compile(r"\b(?:если|в случае|при условии|может быть|возможно)\b")


def _normalized(text):
    text = " ".join(text.casefold().replace("ё", "е").split())
    return re.sub(r"№\s*", "№", text)


def lookup_link(policy: Policy) -> RuleLink | None:
    links = local_links()
    if not links or policy.document_id in links:
        return links.get(policy.document_id)
    products, insurers = document_identity(policy)
    if len(products) != 1 or len(insurers) != 1:
        return None
    text = _normalized(" ".join(page.text for page in policy.pages))
    applications = list(_APPLICATION.finditer(text))
    if len(applications) != 1 or _CONFLICT.search(text):
        return None
    prefix = text[:applications[0].start()]
    sentence_start = max(prefix.rfind(mark) for mark in ".!?") + 1
    if _CONDITIONAL.search(prefix, sentence_start):
        return None
    start = applications[0].end()
    matches = {}
    for link in links.values():
        if not link.insurer or link.insurer not in insurers or link.product not in products:
            continue
        reference = _normalized(link.reference)
        if "№" not in reference or not re.search(r"\b(?:19|20)\d{2}\b", reference):
            continue
        if text.startswith(reference, start) and not re.match(r"[\w/-]|\.\d", text[start + len(reference):]):
            matches[link.digest] = link
    return next(iter(matches.values())) if len(matches) == 1 else None
