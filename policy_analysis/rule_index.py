"""Локальный индекс для правил и полисов."""

import argparse
import json
import os
import re
from contextlib import contextmanager
from hashlib import sha256
from inspect import getsource
from heapq import nsmallest
from struct import Struct
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import sleep

from . import semantic_features
from .registry import load_document, load_registry, normalize_insurer
from .semantic_features import embed

_INDEX_VERSION = 2
_VECTOR = Struct("<512f")
_SNAPSHOT_FILE = "active-corpus.json"
_EMBEDDING_FINGERPRINT = sha256(getsource(semantic_features).encode("utf-8")).hexdigest()


@contextmanager
def _atomic_text_file(path: Path):
    temp_path = None
    try:
        with NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as temp:
            temp_path = Path(temp.name)
            yield temp
        # Windows cannot replace an open temporary file. A concurrent reader
        # can also briefly hold the destination without delete sharing.
        for attempt in range(4):
            try:
                os.replace(temp_path, path)
                break
            except PermissionError as error:
                if getattr(error, "winerror", None) not in (32, 33) or attempt == 3:
                    raise
                sleep(0.05 * (attempt + 1))
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def build_index(registry_path: Path, directory: Path, *, documents_root: Path | None = None) -> dict:
    """Опубликовать снимок только после записи всех фрагментов."""
    registry = load_registry(registry_path)
    if not registry:
        raise ValueError("Реестр документов пуст.")
    documents = {}
    for name, entry in registry.items():
        try:
            if documents_root is None:
                documents[name] = load_document(registry_path.parent, entry)
            else:
                documents[name] = load_document(
                    registry_path.parent, entry, documents_root=documents_root,
                )
        except (OSError, ValueError) as error:
            raise ValueError(f"Не удалось индексировать {name}: {error}") from error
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
    with _atomic_text_file(records_file) as temp:
        for _, passage, metadata in records:
            vector = _VECTOR.pack(*embed(passage)).hex()
            temp.write(json.dumps([passage, metadata, vector], ensure_ascii=False) + "\n")

    snapshot = {
        "collection": collection_name, "documents": len(documents), "fragments": len(records),
        "embedding_fingerprint": _EMBEDDING_FINGERPRINT,
        "pages_without_text": {
            name: [page.page_number for page in document.pages if not page.text.strip()]
            for name, document in documents.items() if any(not page.text.strip() for page in document.pages)
        },
    }
    with _atomic_text_file(directory / _SNAPSHOT_FILE) as temp:
        json.dump(snapshot, temp, ensure_ascii=False)
    return snapshot


_CLAUSE_QUERY = re.compile(
    r"(?:\b(?:пункт(?:а|е|у|ом)?|пп?|раздел(?:а|е)?)\.?\s*№?\s*|^\s*(?=\d+\.))"
    r"(\d+(?:\.\d+)*)(?![\w]|\.\d)", re.I,
)
_STOP_WORDS = {"при", "или", "для", "как", "что", "если", "это", "где", "когда", "какие", "какой"}


def _tokens(text):
    return re.findall(r"[^\W_]+", text.casefold().replace("ё", "е"))


def semantic_search(
    directory: Path, query: str, *, limit: int = 5,
    insurance_type: str | None = None, registry_ids: list[str] | None = None,
    document_kind: str | None = None, insurer: str | None = None,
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
    clause = _CLAUSE_QUERY.search(query)
    words = _tokens(_CLAUSE_QUERY.sub(" ", query))
    terms = {word for word in words if len(word) >= 3 and word not in _STOP_WORDS}
    phrase = " " + " ".join(words) + " " if len(words) >= 2 and terms else None
    query_vector = embed(query)
    registry_filter = set(registry_ids) if registry_ids is not None else None
    insurer_filter = normalize_insurer(insurer) if insurer is not None else None

    def candidates():
        with (directory / (collection + ".jsonl")).open(encoding="utf-8") as file:
            for line in file:
                passage, source, packed = json.loads(line)
                if insurance_type is not None and source["insurance_type"] != insurance_type:
                    continue
                if insurer_filter is not None and normalize_insurer(source["insurer"]) != insurer_filter:
                    continue
                if document_kind is not None and source["kind"] != document_kind:
                    continue
                if registry_filter is not None and source["registry_id"] not in registry_filter:
                    continue
                # Оцениваем и фрагменты с низкой векторной близостью: номер может
                # находиться только в метаданных продолжения пункта на другой странице.
                same_clause = clause and source.get("clause_number") == clause[1]
                if clause and not words and not same_clause:
                    continue
                vector = _VECTOR.unpack(bytes.fromhex(packed))
                similarity = sum(left * right for left, right in zip(query_vector, vector))
                tokens = _tokens(passage)
                overlap = len(terms.intersection(tokens)) / len(terms) if terms else 0.0
                exact = phrase and phrase in " " + " ".join(tokens) + " "
                if not same_clause and similarity < 0.12 and overlap < 0.5:
                    continue
                score = 0.5 * similarity + 0.3 * overlap + (0.2 if exact else 0.0)
                if same_clause:
                    score = 0.55 + 0.45 * score
                yield {"text": passage, "source": {"clause_number": None, "source_url": None, **source},
                       "distance": max(0.0, 1 - score)}

    return nsmallest(limit, candidates(), key=lambda item: item["distance"])


def main() -> None:
    parser = argparse.ArgumentParser(description="Локальный индекс документов и поиск.")
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("build")
    build.add_argument("registry", type=Path)
    build.add_argument("directory", type=Path)
    build.add_argument("--documents-root", type=Path, help="Локальная копия ветки document-examples.")
    search = commands.add_parser("search")
    search.add_argument("directory", type=Path)
    search.add_argument("query")
    search.add_argument("--limit", type=int, default=5)
    search.add_argument("--insurance-type", choices=("kasko", "osago", "dms"))
    search.add_argument("--insurer", help="Название страховщика из реестра.")
    search.add_argument("--document-kind", choices=("policy", "rules", "tariffs"))
    search.add_argument("--registry-id", action="append")
    args = parser.parse_args()
    try:
        if args.command == "build":
            result = build_index(args.registry, args.directory, documents_root=args.documents_root)
        else:
            result = semantic_search(
                args.directory, args.query, limit=args.limit,
                insurance_type=args.insurance_type, registry_ids=args.registry_id,
                insurer=args.insurer, document_kind=args.document_kind,
            )
    except (OSError, ValueError) as error:
        parser.exit(1, f"Ошибка: {error}\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
