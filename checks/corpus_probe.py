"""Проверка локальных коллекций без отправки документов модели."""

from collections import Counter

from policy_analysis import chroma_index, rule_index
from policy_analysis.paths import STATE_ROOT


def probe(directory, allowed):
    snapshot = rule_index._read_snapshot(directory)
    with chroma_index._client(directory) as client:
        collection = client.get_collection(chroma_index._name(snapshot), embedding_function=None)
        if not chroma_index._ready(collection, snapshot):
            raise ValueError(f"{directory.name}: коллекция не готова")
        documents = {}
        counts = Counter()
        for _, source, vector in rule_index._jsonl_records(directory, snapshot):
            if source["kind"] not in allowed:
                raise ValueError("Неверный тип документа")
            digest = source["document_id"]
            if digest not in documents:
                documents[digest] = source
                counts[source["kind"]] += 1
                found = collection.query(query_embeddings=[list(vector)], n_results=1,
                                         where={"document_id": digest}, include=["metadatas", "distances"])
                if (not found["ids"][0] or found["metadatas"][0][0]["document_id"] != digest
                        or found["distances"][0][0] > 0.001):
                    raise ValueError(f"Не найден фрагмент {source['registry_id']}")
        if len(documents) != snapshot["documents"]:
            raise ValueError("Неверное число уникальных PDF")
        print(directory.name, dict(counts), snapshot["fragments"])
        return set(documents)


if __name__ == "__main__":
    root = STATE_ROOT / ".chroma"
    base = probe(root / "public-v2", {"rules", "tariffs"})
    examples = probe(root / "examples", {"example"})
    if base & examples:
        raise ValueError("Один PDF присутствует в обеих коллекциях")
    print("Уникальных PDF в ChromaDB", len(base | examples))
