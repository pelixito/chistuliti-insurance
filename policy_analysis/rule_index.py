"""Локальный индекс для правил и полисов."""

import argparse
import json
import os
import re
from hashlib import sha256
from inspect import getsource
from heapq import nsmallest
from struct import Struct
from pathlib import Path
from tempfile import NamedTemporaryFile

from . import semantic_features
from .registry import load_document, load_registry
from .semantic_features import embed

_INDEX_VERSION = 2
_VECTOR = Struct("<512f")
_SNAPSHOT_FILE = "active-corpus.json"
_EMBEDDING_FINGERPRINT = sha256(getsource(semantic_features).encode("utf-8")).hexdigest()


def build_index(registry_path: Path, directory: Path) -> dict:
    """Опубликовать снимок только после записи всех фрагментов."""
    registry = load_registry(registry_path)
    if not registry:
        raise ValueError("Реестр документов пуст.")
    documents = {
        name: load_document(registry_path.parent, entry) for name, entry in registry.items()
    }
    fingerprint = {
        name: [entry.model_dump(mode="json"), documents[name].document_id]
        for name, entry in registry.items()
    }
    records = []
    for name, document in documents.items():
        entry = registry[name]
        base = {
            "registry_id": name,
            "document_id": document.document_id,
            "source_file": document.source,
            "insurer": entry.insurer,
            "insurance_type": entry.insurance_type,
            "kind": entry.kind,
            "edition": entry.edition,
        }
        source_url = str(entry.source_url) if entry.source_url is not None else document.source_url
        if source_url:
            base["source_url"] = source_url
        if document.source_url:
            base["pdf_url"] = document.source_url
        for ordinal, fragment in enumerate(document.clause_fragments):
            metadata = {**base, "page": fragment.source.page_number}
            if fragment.source.clause_number is not None:
                metadata["clause_number"] = fragment.source.clause_number
            if fragment.section_id is not None:
                metadata["section_id"] = fragment.section_id
            records.append((f"{name}:{ordinal}", fragment.text, metadata))

    if not records:
        raise ValueError("В документах не найдено фрагментов для индекса.")
    build_input = [fingerprint, records, _EMBEDDING_FINGERPRINT]
    digest = sha256(json.dumps(build_input, sort_keys=True).encode("utf-8")).hexdigest()[:24]
    collection_name = f"insurance-v{_INDEX_VERSION}-{digest}"
    directory.mkdir(parents=True, exist_ok=True)
    records_file = directory / (collection_name + ".jsonl")
    with NamedTemporaryFile("w", encoding="utf-8", dir=directory, delete=False) as temp:
        temp_path = Path(temp.name)
        try:
            for _, passage, metadata in records:
                vector = _VECTOR.pack(*embed(passage)).hex()
                temp.write(json.dumps([passage, metadata, vector], ensure_ascii=False) + "\n")
            temp.flush()
            os.replace(temp_path, records_file)
        finally:
            temp_path.unlink(missing_ok=True)

    snapshot = {
        "collection": collection_name, "documents": len(documents), "fragments": len(records),
        "embedding_fingerprint": _EMBEDDING_FINGERPRINT,
    }
    with NamedTemporaryFile(
        "w", encoding="utf-8", dir=directory, prefix=".corpus-", delete=False
    ) as temp:
        json.dump(snapshot, temp, ensure_ascii=False)
    try:
        os.replace(temp.name, directory / _SNAPSHOT_FILE)
    finally:
        Path(temp.name).unlink(missing_ok=True)
    return snapshot


def semantic_search(
    directory: Path, query: str, *, limit: int = 5,
    insurance_type: str | None = None, registry_ids: list[str] | None = None,
    document_kind: str | None = None,
) -> list[dict]:
    """Вернуть дословные фрагменты и метаданные наиболее близких результатов."""
    if not re.search(r"[^\W_]", query) or limit < 1:
        raise ValueError("Нужен текст запроса и положительный лимит.")
    if registry_ids is not None and not registry_ids:
        return []
    try:
        snapshot = json.loads((directory / _SNAPSHOT_FILE).read_text(encoding="utf-8"))
    except FileNotFoundError as error:
        raise ValueError("Индекс не найден. Сначала выполните команду build.") from error
    if snapshot.get("embedding_fingerprint") != _EMBEDDING_FINGERPRINT:
        raise ValueError("Векторизация изменилась. Пересоберите индекс командой build.")
    collection = snapshot.get("collection", "")
    if not isinstance(collection, str) or not re.fullmatch(r"insurance-v2-[0-9a-f]{24}", collection):
        raise ValueError("Формат индекса изменился. Пересоберите индекс командой build.")
    query_vector = embed(query)
    registry_filter = set(registry_ids) if registry_ids is not None else None

    def candidates():
        with (directory / (collection + ".jsonl")).open(encoding="utf-8") as file:
            for line in file:
                passage, source, packed = json.loads(line)
                if insurance_type is not None and source["insurance_type"] != insurance_type:
                    continue
                if document_kind is not None and source["kind"] != document_kind:
                    continue
                if registry_filter is not None and source["registry_id"] not in registry_filter:
                    continue
                vector = _VECTOR.unpack(bytes.fromhex(packed))
                similarity = sum(left * right for left, right in zip(query_vector, vector))
                if similarity >= 0.12:
                    yield {"text": passage, "source": {"clause_number": None, "source_url": None, **source},
                           "distance": max(0.0, 1 - similarity)}

    return nsmallest(limit, candidates(), key=lambda item: item["distance"])


def main() -> None:
    parser = argparse.ArgumentParser(description="Локальный индекс документов и поиск.")
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("build")
    build.add_argument("registry", type=Path)
    build.add_argument("directory", type=Path)
    search = commands.add_parser("search")
    search.add_argument("directory", type=Path)
    search.add_argument("query")
    search.add_argument("--limit", type=int, default=5)
    search.add_argument("--insurance-type", choices=("kasko", "osago", "dms"))
    search.add_argument("--registry-id", action="append")
    args = parser.parse_args()
    try:
        if args.command == "build":
            result = build_index(args.registry, args.directory)
        else:
            result = semantic_search(
                args.directory, args.query, limit=args.limit,
                insurance_type=args.insurance_type, registry_ids=args.registry_id,
            )
    except (OSError, ValueError) as error:
        parser.exit(1, f"Ошибка: {error}\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
