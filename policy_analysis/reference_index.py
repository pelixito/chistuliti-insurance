"""Отдельный локальный поиск по опубликованным примерам договоров."""

import argparse
import json
import re
from collections import Counter
from hashlib import sha256
from pathlib import Path

from .paths import STATE_ROOT
from .rule_index import _read_snapshot, publish_records, semantic_search

EXAMPLES = STATE_ROOT / ".chroma" / "examples"


def _chunks(page):
    # Не склеиваем разные страницы. Сохраняем исходную цитату.
    start = 0
    while start < len(page):
        end = min(start + 750, len(page))
        if end < len(page):
            boundary = max(page.rfind(sep, start + 350, end) for sep in (". ", "\n"))
            if boundary < 0:
                boundary = page.rfind(" ", start + 350, end)
            if boundary >= 0:
                end = boundary + 1
        text = page[start:end].strip()
        if re.search(r"[а-яА-ЯёЁ]{3}", text):
            yield text
        start = end


def build_examples(sources, directory=EXAMPLES, *, require_chroma=True):
    records, hashes, urls = [], {}, set()
    products = Counter()
    for doc in sources:
        digest = sha256(doc.data).hexdigest()
        if digest in hashes.values() or doc.key in hashes:
            continue
        base = dict(registry_id=doc.key, insurance_type=doc.product, document_id=digest,
                    kind="example", insurer="", source_url=doc.url, pages=doc.pages,
                    example_kind=doc.kind)
        before = len(records)
        seen = set()
        for number, page in enumerate(doc.text_pages, 1):
            for text in _chunks(page):
                normalized = " ".join(text.casefold().split())
                if normalized not in seen:
                    records.append((f"{doc.key}:{len(records)}", text, {**base, "page": number}))
                    seen.add(normalized)
        if len(records) > before:
            hashes[doc.key] = digest
            products[doc.product] += 1
            urls.add(doc.url)
    return publish_records(directory, hashes, records, {
        "corpus": "examples", "sources": len(urls), "products": dict(products),
    }, require_chroma=require_chroma)


def search_examples(directory, query="", product=None):
    if product not in (None, "kasko", "osago", "dms"):
        raise ValueError("Выберите КАСКО, ОСАГО или ДМС.")
    if len(query) > 400 or (query.strip() and not any(c.isalnum() for c in query)):
        raise ValueError("Введите запрос до 400 символов с буквами или цифрами.")
    results = []
    if not (directory / "active-corpus.json").exists():
        return dict(documents=0, sources=0, fragments=0, results=results)
    snapshot = _read_snapshot(directory)
    if snapshot.get("corpus") != "examples":
        raise ValueError("Проверьте индекс примеров.")
    if query.strip():
        hits = semantic_search(directory, query.strip(), insurance_type=product,
                               document_kind="example", limit=20)
        seen, quotes = set(), set()
        for hit in hits:
            source = hit["source"]
            key = source["registry_id"]
            quote = " ".join(hit["text"].casefold().split())
            if key in seen or quote in quotes:
                continue
            results.append(dict(key=key, product=source["insurance_type"], kind=source["example_kind"],
                                url=source["source_url"], pages=source["pages"], page=source["page"],
                                text=hit["text"]))
            seen.add(key)
            quotes.add(quote)
            if len(results) == 5:
                break
    return {**{field: snapshot[field] for field in ("documents", "sources", "fragments")},
            "results": results}


def main():
    from .reference_sources import iter_sources

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archives", type=Path)
    args = parser.parse_args()
    print(json.dumps(build_examples(iter_sources(args.archives)), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
