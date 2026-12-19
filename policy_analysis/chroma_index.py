"""Локальная коллекция ChromaDB для снимка публичного индекса."""

from contextlib import contextmanager
from hashlib import sha256
from inspect import getsource
from itertools import islice

from .registry import normalize_insurer

_DIRECTORY = "chroma-v2"
_COLLECTION_SUFFIX = "-chroma-v1"
_INSURER_FINGERPRINT = sha256(getsource(normalize_insurer).encode("utf-8")).hexdigest()[:10]


class ChromaUnavailable(ValueError):
    """Коллекция отсутствует или не готова к поиску."""


@contextmanager
def _client(directory):
    try:
        import chromadb
        from chromadb.config import Settings
        from chromadb.errors import ChromaError
    except (ImportError, OSError, RuntimeError) as error:
        raise ChromaUnavailable("Установите зависимости из requirements-search.txt.") from error
    try:
        path = str((directory / _DIRECTORY).resolve())
        with chromadb.PersistentClient(path=path, settings=Settings(anonymized_telemetry=False)) as client:
            yield client
    except (ChromaError, OSError, RuntimeError, TypeError, ValueError) as error:
        if isinstance(error, ChromaUnavailable):
            raise
        raise ChromaUnavailable(str(error)) from error


def _name(snapshot):
    return f"{snapshot['collection']}{_COLLECTION_SUFFIX}-{_INSURER_FINGERPRINT}"


def _metadata(snapshot):
    return {
        "snapshot": snapshot["collection"],
        "embedding_fingerprint": snapshot["embedding_fingerprint"],
        "fragments": snapshot["fragments"],
    }


def _ready(collection, snapshot):
    return (collection.metadata == {**_metadata(snapshot), "ready": True}
            and collection.count() == snapshot["fragments"])


def import_records(directory, snapshot, records):
    """Импортировать существующий JSONL без повторного чтения PDF."""
    metadata = _metadata(snapshot)
    with _client(directory) as client:
        collection = client.get_or_create_collection(
            _name(snapshot), embedding_function=None,
            configuration={"hnsw": {"space": "cosine"}},
            metadata={**metadata, "ready": False},
        )
        if _ready(collection, snapshot):
            return collection.name
        if collection.metadata == {**metadata, "ready": True}:
            collection.modify(metadata={**metadata, "ready": False})
        elif collection.metadata != {**metadata, "ready": False}:
            raise ChromaUnavailable("Метаданные коллекции не совпадают со снимком JSONL.")
        imported = 0
        records = iter(records)
        while batch := list(islice(records, 256)):
            passages, sources, vectors = zip(*batch, strict=True)
            collection.upsert(
                ids=[str(imported + index) for index in range(len(batch))],
                documents=list(passages),
                metadatas=[{**source, "insurer_key": normalize_insurer(source["insurer"])}
                           for source in sources],
                embeddings=[list(vector) for vector in vectors],
            )
            imported += len(batch)
        if imported != snapshot["fragments"] or collection.count() != imported:
            raise ChromaUnavailable("Число записей ChromaDB не совпадает со снимком JSONL.")
        collection.modify(metadata={**metadata, "ready": True})
        return collection.name


def _where(filters):
    terms = [
        {key: {"$in": list(value)} if isinstance(value, tuple) else value}
        for key, value in filters.items()
    ]
    if len(terms) > 1:
        return {"$and": terms}
    return terms[0] if terms else None


def _hits(ids, documents, metadatas, embeddings):
    if not ids:
        return
    for key, text, metadata, vector in zip(ids, documents, metadatas, embeddings, strict=True):
        source = {field: value for field, value in metadata.items() if field != "insurer_key"}
        yield key, (text, source, vector)


def candidates(directory, snapshot, filters, vector, limit, clause_number, *, exact_only, hints=()):
    """Совместить векторных кандидатов с полным набором точных пунктов."""
    if not (directory / _DIRECTORY).is_dir():
        return None
    include = ["documents", "metadatas", "embeddings"]
    with _client(directory) as client:
        collection = client.get_collection(_name(snapshot), embedding_function=None)
        if not _ready(collection, snapshot):
            raise ChromaUnavailable("Коллекция ChromaDB не соответствует активному снимку.")
        records = {}
        if not exact_only:
            result = collection.query(
                query_embeddings=[vector],
                where=_where(filters),
                n_results=min(snapshot["fragments"], max(96, limit * 8)),
                include=include,
            )
            records.update(_hits(result["ids"][0], result["documents"][0],
                                 result["metadatas"][0], result["embeddings"][0]))
        if hints:
            # Вектор короткого запроса может не включать официальную формулировку.
            result = collection.get(where=_where(filters), limit=256, include=include,
                                    where_document={"$or": [{"$contains": word} for word in hints]})
            records.update(_hits(result["ids"], result["documents"],
                                 result["metadatas"], result["embeddings"]))
        if clause_number is not None:
            result = collection.get(where=_where({**filters, "clause_number": clause_number}),
                                    include=include)
            records.update(_hits(result["ids"], result["documents"],
                                 result["metadatas"], result["embeddings"]))
        return records.values()
