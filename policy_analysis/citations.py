"""Дополнить ответ K3 проверенными ссылками из переданных Clause."""

import argparse
import json
from pathlib import Path


def attach_citations(agent_input: dict, result: dict) -> dict:
    """Сохранить основной вывод агента и показать документы, связанные с ним."""
    if result.get("status") != "decided":
        return result

    verdict = result["verdict"]
    clauses = agent_input["clauses"]
    matched = [
        clause for clause in clauses
        if clause["quote"] == verdict["quote"] and clause["source"] == verdict["source"]
    ]
    if not matched:
        raise ValueError("Цитата вердикта отсутствует в исходных Clause.")
    primary = matched[0]
    evidence = [("basis", primary)]
    evidence.extend(("continuation", item) for item in primary.get("supporting_quotes", []))

    # Для исключения из правил видны и оговорки первоначального покрытия в полисе.
    if primary["source"].get("document_kind") == "rules":
        for clause in clauses:
            if clause["kind"] == "coverage" and clause["source"].get("document_kind") == "policy":
                evidence.append(("context", clause))
                evidence.extend(("continuation", item) for item in clause.get("supporting_quotes", []))

    citations = []
    seen = set()
    for role, item in evidence:
        source = item["source"]
        key = (source["document_id"], source["page"], source.get("clause_number"), item["quote"])
        if key not in seen:
            citations.append({"role": role, "quote": item["quote"], "source": source})
            seen.add(key)
    return {**result, "verdict": {**verdict, "citations": citations}}


def main() -> None:
    parser = argparse.ArgumentParser(description="Добавить к вердикту K3 ссылки из входных данных.")
    parser.add_argument("agent_input", type=Path)
    parser.add_argument("verdict", type=Path)
    args = parser.parse_args()
    try:
        incoming = json.loads(args.agent_input.read_text(encoding="utf-8"))
        verdict = json.loads(args.verdict.read_text(encoding="utf-8"))
        if "verdict_result" in verdict:
            result = {**verdict, "verdict_result": attach_citations(incoming, verdict["verdict_result"])}
        else:
            result = attach_citations(incoming, verdict)
    except (OSError, ValueError, TypeError, KeyError) as error:
        parser.exit(1, f"Ошибка: {error}\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
