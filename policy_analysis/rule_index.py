"""Локальный индекс для правил и полисов."""

import argparse
import json
import logging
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

from . import chroma_index, semantic_features
from .registry import load_document, load_registry, normalize_insurer
from .semantic_features import embed
from .search_relevance import evidence_for

_INDEX_VERSION = 2
_VECTOR = Struct("<512f")
_SNAPSHOT_FILE = "active-corpus.json"
_EMBEDDING_FINGERPRINT = sha256(getsource(semantic_features).encode("utf-8")).hexdigest()
LOG = logging.getLogger("policy_analysis.rule_index")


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


def build_index(registry_path: Path, directory: Path, *, documents_root: Path | None = None,
                require_chroma: bool = False) -> dict:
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

    return publish_records(directory, fingerprint, records, {
        "pages_without_text": {
            name: [page.page_number for page in document.pages if not page.text.strip()]
            for name, document in documents.items() if any(not page.text.strip() for page in document.pages)
        },
    }, require_chroma=require_chroma)


def publish_records(directory, fingerprint, records, details, *, require_chroma):
    """Сменить активный снимок только после записи всех обязательных форматов."""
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
        "collection": collection_name, "documents": len(fingerprint), "fragments": len(records),
        "embedding_fingerprint": _EMBEDDING_FINGERPRINT,
        **details,
    }
    if require_chroma:
        chroma_index.import_records(directory, snapshot, _jsonl_records(directory, snapshot))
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


def _read_snapshot(directory: Path) -> dict:
    try:
        snapshot = json.loads((directory / _SNAPSHOT_FILE).read_text(encoding="utf-8"))
    except FileNotFoundError as error:
        raise ValueError("Индекс не найден. Сначала выполните команду build.") from error
    if not isinstance(snapshot, dict):
        raise ValueError("Повреждён снимок индекса. Пересоберите индекс командой build.")
    if snapshot.get("embedding_fingerprint") != _EMBEDDING_FINGERPRINT:
        raise ValueError("Векторизация изменилась. Пересоберите индекс командой build.")
    collection = snapshot.get("collection", "")
    if not isinstance(collection, str) or not re.fullmatch(r"insurance-v2-[0-9a-f]{24}", collection):
        raise ValueError("Формат индекса изменился. Пересоберите индекс командой build.")
    if type(snapshot.get("fragments")) is not int or snapshot["fragments"] < 1:
        raise ValueError("Повреждён снимок индекса. Пересоберите индекс командой build.")
    return snapshot


def _jsonl_records(directory, snapshot):
    with (directory / (snapshot["collection"] + ".jsonl")).open(encoding="utf-8") as file:
        for line in file:
            passage, source, packed = json.loads(line)
            yield passage, source, _VECTOR.unpack(bytes.fromhex(packed))


def import_chroma(directory: Path) -> dict:
    snapshot = _read_snapshot(directory)
    collection = chroma_index.import_records(directory, snapshot, _jsonl_records(directory, snapshot))
    return {"backend": "ChromaDB", "collection": collection, "fragments": snapshot["fragments"]}


def _matches_filters(source, filters):
    for key, expected in filters.items():
        value = normalize_insurer(source["insurer"]) if key == "insurer_key" else source.get(key)
        if isinstance(expected, tuple):
            if value not in expected:
                return False
        elif value != expected:
            return False
    return True


def semantic_search(
    directory: Path, query: str, *, limit: int = 5,
    insurance_type: str | None = None, registry_ids: list[str] | None = None,
    document_kind: str | None = None, insurer: str | None = None,
    document_ids: list[str] | None = None, edition: str | None = None,
) -> list[dict]:
    """Вернуть дословные фрагменты и метаданные наиболее близких результатов."""
    if not re.search(r"[^\W_]", query) or limit < 1:
        raise ValueError("Нужен текст запроса и положительный лимит.")
    if (registry_ids is not None and not registry_ids) or (document_ids is not None and not document_ids):
        return []
    snapshot = _read_snapshot(directory)
    clause = _CLAUSE_QUERY.search(query)
    clause_number = clause[1] if clause else None
    words = _tokens(_CLAUSE_QUERY.sub(" ", query))
    terms = {word for word in words if len(word) >= 3 and word not in _STOP_WORDS}
    phrase = " " + " ".join(words) + " " if len(words) >= 2 and terms else None
    evidence = evidence_for(_CLAUSE_QUERY.sub(" ", query))
    query_vector = embed(query)
    filters = {key: value for key, value in {
        "insurance_type": insurance_type,
        "kind": document_kind,
        "insurer_key": normalize_insurer(insurer) if insurer is not None else None,
        "registry_id": tuple(registry_ids) if registry_ids is not None else None,
        "document_id": tuple(document_ids) if document_ids is not None else None,
        "edition": edition,
    }.items() if value is not None}
    try:
        records = chroma_index.candidates(
            directory, snapshot, filters, query_vector, limit, clause_number,
            exact_only=clause is not None and not words, hints=evidence.hints,
        )
    except chroma_index.ChromaUnavailable as error:
        LOG.warning("ChromaDB недоступна, поиск через JSONL v2: %s", error)
        records = None
    if records is None:
        LOG.info("Поиск по правилам: JSONL v2")
        records = _jsonl_records(directory, snapshot)
    else:
        LOG.info("Поиск по правилам: ChromaDB")

    def candidates():
        for passage, source, vector in records:
            if not _matches_filters(source, filters):
                continue
            same_clause = clause is not None and source.get("clause_number") == clause_number
            if clause and not words and not same_clause:
                continue
            coverage = evidence.coverage(passage)
            if not same_clause and not coverage:
                continue
            similarity = float(sum(left * right for left, right in zip(query_vector, vector)))
            tokens = _tokens(passage)
            overlap = len(terms.intersection(tokens)) / len(terms) if terms else 0.0
            exact = phrase and phrase in " " + " ".join(tokens) + " "
            score = 0.4 * similarity + 0.2 * coverage + 0.2 * overlap + (0.2 if exact else 0.0)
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
    build.add_argument("--chroma", action="store_true", help="Импортировать готовый JSONL в ChromaDB.")
    import_command = commands.add_parser("import-chroma")
    import_command.add_argument("directory", type=Path)
    search = commands.add_parser("search")
    search.add_argument("directory", type=Path)
    search.add_argument("query")
    search.add_argument("--limit", type=int, default=5)
    search.add_argument("--insurance-type", choices=("kasko", "osago", "dms"))
    search.add_argument("--insurer", help="Название страховщика из реестра.")
    search.add_argument("--document-kind", choices=("policy", "rules", "tariffs"))
    search.add_argument("--registry-id", action="append")
    search.add_argument("--document-id", action="append")
    search.add_argument("--edition")
    search.add_argument("--show-backend", action="store_true", help="Показать движок поиска в stderr.")
    args = parser.parse_args()
    try:
        if args.command == "build":
            result = build_index(args.registry, args.directory, documents_root=args.documents_root)
            if args.chroma:
                result["chroma"] = import_chroma(args.directory)
        elif args.command == "import-chroma":
            result = import_chroma(args.directory)
        else:
            if args.show_backend:
                logging.basicConfig(level=logging.INFO, format="%(message)s")
            result = semantic_search(
                args.directory, args.query, limit=args.limit,
                insurance_type=args.insurance_type, registry_ids=args.registry_id,
                insurer=args.insurer, document_kind=args.document_kind,
                document_ids=args.document_id, edition=args.edition,
            )
    except (OSError, ValueError) as error:
        parser.exit(1, f"Ошибка: {error}\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
