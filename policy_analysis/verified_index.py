"""Сборка ChromaDB из публичного кэша и проверенных локальных правил."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from .agent import rule_pack
from .paths import RESOURCE_ROOT, STATE_ROOT
from .registry import RegisteredDocument, load_registry
from .rule_index import build_index


def _entry(insurer, product, edition, digest):
    return RegisteredDocument(
        source=digest + ".pdf", insurer=insurer, insurance_type=product,
        kind="rules", edition=edition, sha256=digest,
    )


# Отдельный список для общего поиска. В links.json могут быть и непубличные документы.
EXTRA = {
    "kasko-maks-09-24": _entry(
        "МАКС", "kasko", "2024-11-27",
        "e5117351ac3d7f99a3bfbd1b152cbcbb01aa736e08d9a33dfdff8dc48a6c0230"),
    "kasko-vsk-171-6": _entry(
        "ВСК", "kasko", "2024-12-20",
        "4f24c7262ef60cf58ecf738bba2a5918073b0ba050ee39946781def5c65708d1"),
    "dms-rshb-ms-3": _entry(
        "РСХБ-Страхование жизни", "dms", "2025-04-23",
        "1177fcbc8d4bd925c51330ce4320b46ac132b9ce87044c1202911fd02687458d"),
}


def verified_entries(*, require_all=True):
    links = {(link.digest, link.product, link.insurer.casefold())
             for link in rule_pack.local_links().values()}
    entries = {key: entry for key, entry in EXTRA.items()
               if (entry.sha256, entry.insurance_type, entry.insurer.casefold()) in links}
    if require_all and len(entries) != len(EXTRA):
        raise ValueError("Нет подтверждённых связей для " + ", ".join(sorted(EXTRA.keys() - entries.keys())))
    return entries


def build_verified_index():
    registry = load_registry(RESOURCE_ROOT / "examples/public-rules/registry.json")
    cache = STATE_ROOT / ".data/public-corpus"
    for entry in registry.values():
        if not (cache / entry.insurance_type / Path(entry.source).name).is_file():
            raise ValueError(f"В локальном кэше отсутствует {Path(entry.source).name}")
    for key, entry in verified_entries().items():
        if key in registry or any(other.sha256 == entry.sha256 for other in registry.values()):
            raise ValueError(f"Повторная запись правил {key}")
        registry[key] = entry.model_copy(update={"source": str(rule_pack.ROOT / entry.source)})
    with TemporaryDirectory() as temp:
        path = Path(temp) / "registry.json"
        path.write_text(json.dumps({key: entry.model_dump(mode="json") for key, entry in registry.items()}),
                        encoding="utf-8")
        return build_index(path, STATE_ROOT / ".chroma/public-v2", documents_root=cache, require_chroma=True)


if __name__ == "__main__":
    try:
        print(json.dumps(build_verified_index(), ensure_ascii=False))
    except (OSError, ValueError) as error:
        raise SystemExit(str(error)) from error
