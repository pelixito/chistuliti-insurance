"""Подбор правил из доверенного реестра по ссылке в договоре."""

import re
from dataclasses import replace
from functools import lru_cache
from hashlib import sha256
from pathlib import PurePosixPath

import httpx

from .models import Policy
from .paths import RESOURCE_ROOT
from .pdf_ingestion import read_policy_pdf_bytes
from .registry import RegisteredDocument, load_registry

_REGISTRY = RESOURCE_ROOT / "examples" / "public-rules" / "registry.json"
_PRODUCTS = {"каско": "kasko", "осаго": "osago", "дмс": "dms"}
_PRODUCT = re.compile(r"\b(?:каско|осаго|дмс)\b")
_PRODUCT_LINE = re.compile(
    r"^(?:страховой\s+полис|полис|вид страхования|страховой продукт|продукт)\b"
)
_INSURER = re.compile(r"^страховщик\s*[:：–—-]\s*(.*)$")
_MAX_BYTES = 32 * 1024 * 1024


def _company(name: str) -> str:
    name = " ".join(name.casefold().split()).replace("‑", "-")
    name = re.sub(r'^(?:спао|пао|ао|ооо|сао)(?=\s|[«"“„])\s*', "", name)
    return name.strip('«»"“”„ .')


def exact_entry(policy: Policy, edition: str) -> RegisteredDocument | None:
    # Проверяем реквизиты на всех страницах, включая приложения и второй полис.
    # Сохраняем консервативную проверку всех названий продуктов в шапке.
    header = policy.pages[0].text[:3000].casefold() if policy.pages else ""
    products = set(_PRODUCT.findall(header))
    insurers = set()
    for page in policy.pages:
        for raw in page.text.splitlines():
            line = " ".join(raw.casefold().split())
            if match := _INSURER.fullmatch(line):
                insurers.add(_company(match[1]))
            if _PRODUCT_LINE.match(line) or line in _PRODUCTS:
                products.update(_PRODUCT.findall(line))
    if len(products) != 1 or len(insurers) != 1 or "" in insurers:
        return None
    product = _PRODUCTS[products.pop()]
    matches = [
        entry for entry in load_registry(_REGISTRY).values()
        if entry.kind == "rules" and entry.insurance_type == product
        and _company(entry.insurer) in insurers and entry.edition == edition
    ]
    return matches[0] if len(matches) == 1 else None


@lru_cache(maxsize=4)
def _download(source: str, digest: str) -> Policy:
    with httpx.stream("GET", source, follow_redirects=False, timeout=5) as response:
        response.raise_for_status()
        data = bytearray()
        for block in response.iter_bytes():
            if len(data) + len(block) > _MAX_BYTES:
                raise ValueError("Превышен размер правил.")
            data.extend(block)
    if sha256(data).hexdigest() != digest:
        raise ValueError("Контрольная сумма правил не совпадает.")
    rules = read_policy_pdf_bytes(bytes(data), PurePosixPath(source).name)
    return replace(rules, source_url=source)


def registered_rules(policy: Policy, edition: str, attachment: Policy | None = None) -> Policy | None:
    """Сверить приложенный PDF или получить проверенную копию без передачи полиса."""
    try:
        entry = exact_entry(policy, edition)
        if not entry or not entry.sha256:
            return None
        if attachment is not None:
            return attachment if attachment.document_id == entry.sha256 else None
        if not re.fullmatch(r"https://raw\.githubusercontent\.com/pelixito/chistuliti-insurance/"
                            r"[a-f0-9]{40}/[\w/-]+\.pdf", entry.source):
            return None
        return _download(entry.source, entry.sha256)
    except (OSError, ValueError, httpx.HTTPError):
        return None


def with_rule_links(result: dict, rules: Policy | None) -> dict:
    if not rules or not rules.source_url:
        return result
    result["public_rules"] = {"name": rules.source, "pdf_url": rules.source_url}
    groups = [result, result.get("verdict") or {}, *result.get("fields", []), *result.get("risks", [])]
    for group in groups:
        for citation in group.get("citations", []):
            source = citation["source"]
            if source["document_kind"] == "rules" and source["document_id"] == rules.document_id:
                source["pdf_url"] = rules.source_url
    return result
