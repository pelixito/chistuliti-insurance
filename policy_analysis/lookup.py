"""Поиск фрагментов с точными ссылками по текстовому запросу."""

import argparse
import json
import re
from dataclasses import asdict

from .models import ClauseFragment, Policy
from .pdf_ingestion import PdfInputError, read_policy_pdf

_TERMS = re.compile(r"[^\W_]+", re.UNICODE)


def find_fragments(policy: Policy, query: str, limit: int = 5) -> list[ClauseFragment]:
    """Ранжировать фрагменты по совпавшим словам и наличию полной фразы."""
    terms = _TERMS.findall(query.casefold().replace("ё", "е"))
    if not terms:
        raise ValueError("Нужен поисковый запрос.")
    if limit < 1:
        raise ValueError("Лимит выдачи должен быть положительным.")

    phrase = " ".join(terms)
    query_terms = set(terms)
    ranked = []
    for fragment in policy.clause_fragments:
        words = _TERMS.findall(fragment.text.casefold().replace("ё", "е"))
        matches = len(query_terms.intersection(words))
        if matches:
            exact = f" {phrase} " in f" {' '.join(words)} "
            ranked.append((matches, exact, fragment))
    ranked.sort(key=lambda item: item[:2], reverse=True)
    return [fragment for _, _, fragment in ranked[:limit]]


def main() -> None:
    parser = argparse.ArgumentParser(description="Найти фрагменты PDF с источниками.")
    parser.add_argument("pdf", help="Локальный PDF или HTTP(S)-ссылка")
    parser.add_argument("query")
    parser.add_argument("--limit", default=5, type=int)
    args = parser.parse_args()
    try:
        policy = read_policy_pdf(args.pdf)
        found = find_fragments(policy, args.query, args.limit)
    except (PdfInputError, ValueError) as error:
        parser.exit(1, f"Ошибка: {error}\n")
    print(json.dumps({
        "document_id": policy.document_id,
        "source": policy.source,
        "matches": [asdict(fragment) for fragment in found],
    }, indent=2))


if __name__ == "__main__":
    main()
