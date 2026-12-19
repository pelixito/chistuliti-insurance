"""Подбор правил из доверенного реестра по ссылке в договоре."""

from datetime import date
import os
import re
from dataclasses import replace
from functools import lru_cache
from hashlib import sha256
from pathlib import Path, PurePosixPath
from urllib.parse import quote

import httpx

from .models import Policy
from .paths import RESOURCE_ROOT
from .pdf_ingestion import read_policy_pdf_bytes
from .registry import (
    matches_rule_edition, _DATE, _normalize_edition, _editions, RegisteredDocument, document_identity, load_document, load_registry, normalize_insurer, regulation_references,
)

_REGISTRY = RESOURCE_ROOT / "examples" / "public-rules" / "registry.json"
_MAX_BYTES = 32 * 1024 * 1024


def known_rules_pdf(document_id: str) -> bool:
    """Распознать правила даже с титульным листом без явного заголовка."""
    try:
        return any(entry.kind == "rules" and entry.sha256 == document_id
                   for entry in load_registry(_REGISTRY).values())
    except (OSError, ValueError):
        return False


_SIGNED = re.compile(
    rf"\b(?:дата\s+(?:заключения\s+(?:договора|полиса)|акцепта)|договор\s+заключ[её]н)"
    rf"\s*[:—-]?\s*({_DATE})(?![\w/-]|\.\d)", re.I,
)
_AS_OF = re.compile(
    r"\bв редакции,?\s+действующ\w+ на (?:дату|момент) (?:заключения (?:договора|полиса)|акцепта)\b", re.I,
)


def dated_entry(policy: Policy) -> RegisteredDocument | None:
    """Выбор только по явной отсылке к периоду, подтверждённому в реестре."""
    text = " ".join(" ".join(page.text for page in policy.pages).casefold().split())
    if not _AS_OF.search(text) or _editions(text) or re.search(
            r"\b(?:не применяются|вместо|утративш\w* силу|не действуют)\b", text):
        return None
    try:
        dates = {date.fromisoformat(_normalize_edition(raw)) for raw in _SIGNED.findall(text)}
        if len(dates) != 1:
            return None
        signed = dates.pop()
        products, insurers = document_identity(policy)
        candidates = []
        for entry in load_registry(_REGISTRY).values():
            if (entry.kind != "rules" or not entry.sha256 or entry.reference_number
                    or products != {entry.insurance_type} or insurers != {normalize_insurer(entry.insurer)}
                    or not (entry.effective_from and entry.verified_through and entry.rules_title)):
                continue
            if not date.fromisoformat(entry.effective_from) <= signed <= date.fromisoformat(entry.verified_through):
                continue
            title = re.escape(entry.rules_title.casefold())
            references = list(re.finditer(r"\b" + title + r"\b[^.;!?]{0,80}" + _AS_OF.pattern, text))
            if references and len(references) == len(_AS_OF.findall(text)):
                candidates.append(entry)
        return candidates[0] if len(candidates) == 1 else None
    except (OSError, ValueError):
        return None


def exact_entry(policy: Policy, edition: str) -> RegisteredDocument | None:
    # Проверяем реквизиты на всех страницах, включая приложения и второй полис.
    # Сохраняем консервативную проверку всех названий продуктов в шапке.
    products, insurers = document_identity(policy)
    if len(products) != 1 or len(insurers) != 1 or "" in insurers:
        return None
    product = next(iter(products))
    regulations = regulation_references("\n".join(page.text for page in policy.pages))
    matches = [
        entry for entry in load_registry(_REGISTRY).values()
        if entry.kind == "rules" and entry.insurance_type == product
        and entry.edition == edition
        and (
            (entry.reference_number is None and normalize_insurer(entry.insurer) in insurers)
            or (
                product == "osago" and normalize_insurer(entry.insurer) == "банк россии"
                and entry.reference_number is not None
                and regulations == {(entry.edition, entry.reference_number)}
            )
        )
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


def cached_rule_pdf(digest: str) -> bytes | None:
    """Выдавать только проверенную копию правил из локального публичного корпуса."""
    root = os.getenv("INSURANCE_DOCUMENTS_ROOT", "").strip()
    if not root or not re.fullmatch(r"[a-f0-9]{64}", digest):
        return None
    try:
        for entry in load_registry(_REGISTRY).values():
            if entry.kind != "rules" or entry.sha256 != digest:
                continue
            match = re.fullmatch(r"https://raw\.githubusercontent\.com/pelixito/chistuliti-insurance/"
                                 r"[a-f0-9]{40}/((?:kasko|osago|dms)/[\w-]+\.pdf)", entry.source)
            if match:
                with (Path(root) / match[1]).open("rb") as stream:
                    data = stream.read(_MAX_BYTES + 1)
                if len(data) <= _MAX_BYTES and sha256(data).hexdigest() == digest:
                    return data
    except (OSError, ValueError):
        return None
    return None


@lru_cache(maxsize=8)
def _verified_local_rules(root: Path, metadata: str) -> Policy:
    # Хеш проверяется заново до каждого обращения к кешу. Храним только публичные правила.
    entry = RegisteredDocument.model_validate_json(metadata)
    document = load_document(_REGISTRY.parent, entry, documents_root=root)
    return replace(document, source_url=f"/api/verified-rules/{entry.sha256}.pdf")


def registered_rules(policy: Policy, edition: str, attachment: Policy | None = None) -> Policy | None:
    """Сверить приложенный PDF или получить проверенную копию без передачи полиса."""
    try:
        entry = exact_entry(policy, edition)
        if not entry or not entry.sha256:
            return None
        if attachment is not None:
            return attachment if attachment.document_id == entry.sha256 else None
        if not re.fullmatch(r"https://raw\.githubusercontent\.com/pelixito/chistuliti-insurance/"
                            r"[a-f0-9]{40}/(?:kasko|osago|dms)/[\w-]+\.pdf", entry.source):
            return None
        local_root = os.getenv("INSURANCE_DOCUMENTS_ROOT", "").strip()
        if local_root:
            if cached_rule_pdf(entry.sha256):
                return _verified_local_rules(Path(local_root), entry.model_dump_json())
            return load_document(_REGISTRY.parent, entry, documents_root=Path(local_root))
        return _download(entry.source, entry.sha256)
    except (OSError, ValueError, httpx.HTTPError):
        return None


def with_rule_links(result: dict, rules: Policy | None) -> dict:
    if not rules or not rules.source_url:
        return result
    result["public_rules"] = {"name": rules.source, "pdf_url": rules.source_url}
    groups = [result, result.get("verdict") or {}, *result.get("fields", []), *result.get("risks", [])]
    groups.extend(result.get("exclusions", []))
    groups.extend(result.get("audit_topics", []))
    for group in groups:
        for citation in group.get("citations", []):
            source = citation["source"]
            if source["document_kind"] == "rules" and source["document_id"] == rules.document_id:
                source["pdf_url"] = rules.source_url
    return result


# https://aslife.ru/about/information/ — даты редакций и ссылки из раскрытия страховщика.
_ALFA_PATHS = {
    "2024-01-17": "iblock/1d9/2je52x1fj7zaz7spnn4wrfezz3h8sjtz/document.pdf",
    "2026-10-19": "196 от 19.10.2026 Прил = Правила ДКМС и страхования от НСиБ .pdf",
    "2026-11-30": "Правила ДКМС и страхования от НСиБ_мед. прогр_5_03122026.pdf",
}
_ALFA_TITLE = "добровольного комплексного медицинского страхования и страхования от несчастных случаев и болезней"


def alfa_edition(policy):
    if document_identity(policy) != ({"dms"}, {"альфастрахование-жизнь"}):
        return None
    text = " ".join(" ".join(page.text for page in policy.pages).lower().split())
    if not re.search(r"\bправил(?:а|ами|ам|ах)? " + _ALFA_TITLE, text):
        return None
    if re.search(r"\b(?:не применя|не действу|вместо|утративш|в отступление)", text):
        return None
    references = re.findall(_ALFA_TITLE + r'[»"]?\s*(?:\(?в )?(?:редакци[ия]\s*)?(?:от\s*)?(' + _DATE + ')', text)
    try:
        dates = {_normalize_edition(raw) for raw in references}
        if len(dates) == 1 and dates == _editions(text):
            version = dates.pop()
            return version if version in _ALFA_PATHS else None
        if not references and not _editions(text) and re.search(
                _ALFA_TITLE + r'[»"]?\s+' + _AS_OF.pattern, text):
            signed = {_normalize_edition(raw) for raw in _SIGNED.findall(text)}
            if len(signed) == 1:
                day = signed.pop()
                # Пограничные даты в каталоге пересекаются. На них редакцию не угадываем.
                if "2024-01-21" <= day < "2026-10-19":
                    return "2024-01-17"
                if "2026-10-19" < day < "2026-11-30":
                    return "2026-10-19"
                if "2026-11-30" < day <= "2026-12-19":
                    return "2026-11-30"
    except ValueError:
        return None
    return None


@lru_cache(maxsize=3)
def alfa_rules(edition):
    """Загружаем только фиксированный адрес издателя, без данных полиса и переходов."""

    source = "https://aslife.ru/api/media/disclosure/documents/" + quote(_ALFA_PATHS[edition])
    with httpx.stream("GET", source, follow_redirects=False, timeout=5) as response:
        response.raise_for_status()
        data = bytearray()
        for block in response.iter_bytes():
            if len(data) + len(block) > _MAX_BYTES:
                raise ValueError("Превышен размер правил.")
            data.extend(block)
    rules = read_policy_pdf_bytes(bytes(data), f"Правила ДМС АльфаСтрахование-Жизнь {edition}.pdf")
    title = " ".join(rules.pages[0].text.lower().split())
    if ("правила " + _ALFA_TITLE not in title or "альфастрахование-жизнь" not in normalize_insurer(title)
            or not matches_rule_edition(rules, edition)):
        raise ValueError("Не удалось подтвердить редакцию правил ДМС.")
    return replace(rules, source_url=source)
