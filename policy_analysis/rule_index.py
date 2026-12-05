"""Локальный индекс ChromaDB для правил и полисов."""

import argparse
import json
import os
import re
from hashlib import sha256
from inspect import getsource
from pathlib import Path
from tempfile import NamedTemporaryFile

from . import semantic_features
from .registry import load_document, load_registry
from .semantic_features import embed

_INDEX_VERSION = 1
_SNAPSHOT_FILE = "active-corpus.json"
_EMBEDDING_FINGERPRINT = sha256(getsource(semantic_features).encode("utf-8")).hexdigest()


def _client(directory: Path):
    try:
        import chromadb
    except ImportError as error:
        raise ValueError("Для индекса установите проект с дополнением .[search].") from error
    return chromadb.PersistentClient(path=str(directory))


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
    with _client(directory) as client:
        collection = client.get_or_create_collection(
            name=collection_name, embedding_function=None,
            configuration={"hnsw": {"space": "cosine"}},
        )
        if collection.count() != len(records):
            for start in range(0, len(records), 128):
                batch = records[start:start + 128]
                ids, texts, metadata = zip(*batch)
                collection.upsert(
                    ids=list(ids), documents=list(texts), metadatas=list(metadata),
                    embeddings=[embed(text) for text in texts],
                )
            if collection.count() != len(records):
                raise ValueError("ChromaDB записала не все фрагменты.")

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
    filters = []
    if insurance_type is not None:
        filters.append({"insurance_type": insurance_type})
    if document_kind is not None:
        filters.append({"kind": document_kind})
    if registry_ids is not None:
        filters.append({"registry_id": {"$in": registry_ids}})
    where = {"$and": filters} if len(filters) > 1 else next(iter(filters), None)
    with _client(directory) as client:
        collection = client.get_collection(name=snapshot["collection"], embedding_function=None)
        result = collection.query(
            query_embeddings=[embed(query)], n_results=min(limit, collection.count()),
            where=where, include=["documents", "metadatas", "distances"],
        )
    return [
        {
            "text": text,
            "source": {"clause_number": None, "source_url": None, **source},
            "distance": distance,
        }
        for text, source, distance in zip(
            result["documents"][0], result["metadatas"][0], result["distances"][0]
        )
    ]


def main() -> None:
    parser = argparse.ArgumentParser(description="Индекс документов и поиск в ChromaDB.")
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
