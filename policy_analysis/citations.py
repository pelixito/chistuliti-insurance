"""Проверка цитат агента и привязка к страницам полиса."""

def attach_citations(agent_input: dict, result: dict) -> dict:
    """Сохранить основной вывод агента и показать документы, связанные с ним."""
    if result.get("status") != "decided":
        return result

    verdict = result["verdict"]
    clauses = agent_input["clauses"]
    matched = [
        (clause, source)
        for clause in clauses
        for source in (clause, *clause.get("supporting_quotes", []))
        if source["quote"] == verdict["quote"] and source["source"] == verdict["source"]
    ]
    if not matched:
        raise ValueError("Цитата вердикта отсутствует в исходных Clause.")
    clause, primary = matched[0]
    evidence = [("basis", primary)]
    evidence.extend(("continuation", item) for item in clause.get("supporting_quotes", []))

    citations = []
    seen = set()
    for role, item in evidence:
        source = item["source"]
        key = (source["document_id"], source["page"], source.get("clause_number"), item["quote"])
        if key not in seen:
            citations.append({"role": role, "quote": item["quote"], "source": source})
            seen.add(key)
    details = {
        **verdict,
        "citations": citations,
        "loss_rub": agent_input.get("case_facts", {}).get("loss_rub"),
        "deductible_kind": (clause.get("deductible") or {}).get("kind"),
    }
    return {**result, "verdict": details}
