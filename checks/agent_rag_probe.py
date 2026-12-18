"""Сверка цитат с локальными публичными PDF. Внешняя модель не вызывается."""

import argparse
import json
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from policy_analysis import rule_index
from policy_analysis.agent.index_context import using_index
from policy_analysis.agent.rag import ranked_rule_fragments
from policy_analysis.analysis import analyze, read_linked_rules
from policy_analysis.clause_references import extract_clause_fragments
from policy_analysis.models import Policy, PolicyPage
from policy_analysis.agent.product import AUDIT_QUERIES


class CitationModel:
    """Возвращает только переданный агентом фрагмент, без оценки его смысла."""

    def __init__(self, hit):
        self.hit = hit

    def invoke(self, messages):
        if "черновик" in messages[0].content:
            return SimpleNamespace(content='{"approved": true}')
        if not messages[-1].content.startswith("{"):
            return SimpleNamespace(content='{"event_id":"document_question"}')
        data = json.loads(messages[-1].content)
        if data.get("scope") == "profile":
            def matches(part):
                return part["kind"] == "rules" and part["text"] == self.hit.text

            available = any(map(matches, data["evidence"]))
            decisions = {row["id"]: available and any(map(matches, row["quotes"])) for row in data["draft"]}
            return SimpleNamespace(content=json.dumps({"decisions": decisions}))
        passage = next(p for p in data["passages"] if p["kind"] == "rules" and p["text"] == self.hit.text)
        citations = [{"index": passage["index"], "quote": passage["text"]}]
        value = "Проверьте это условие."
        if "fields" in data:
            reply = {"risks": [{"label": "Особые условия", "value": value, "citations": citations}]}
        else:
            reply = {"status": "answered", "answer": value, "citations": citations}
        return SimpleNamespace(content=json.dumps(reply))


def check(policy, rules, mode, query):
    hits = ranked_rule_fragments(rules, query)
    hit = next((h for h in hits.values() if len(h.text) <= 1024), None)
    if hit is None:
        raise ValueError("Нет фрагмента нужной редакции для проверки. Проверьте индекс.")
    with patch("policy_analysis.analysis.read_uploaded_policy", return_value=policy), patch(
        "policy_analysis.rule_index.semantic_search", wraps=rule_index.semantic_search
    ) as search:
        result = analyze({"facts": query, "mode": mode}, lambda: CitationModel(hit))
    if not search.called or result["status"] != ("ok" if mode == "profile" else "answered"):
        raise ValueError(f"Не получен ответ с поиском в режиме {mode}.")
    citation = (result if mode == "document" else result["risks"][0])["citations"][0]
    source = citation["source"]
    if (source["document_id"] != rules.document_id or source["document_kind"] != "rules"
            or citation["quote"] != hit.text or source["page"] != hit.source.page_number
            or source["clause_number"] != hit.source.clause_number or source["pdf_url"] != rules.source_url):
        raise ValueError("Цитата или ссылка не совпала с исходным документом.")
    return f"стр. {source['page']}, п. {source['clause_number']}"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("corpus", type=Path)
    parser.add_argument("index", type=Path)
    args = parser.parse_args()
    with using_index(args.index), patch.dict(os.environ, {"INSURANCE_DOCUMENTS_ROOT": str(args.corpus.resolve())}):
        for insurer, date in (("Ингосстрах", "13.05.2025"), ("АльфаСтрахование", "29.05.2025"),
                              ("СОГАЗ", "01.03.2024")):
            text = f"ПОЛИС КАСКО\nСтраховщик: {insurer}\nПрименяются правила страхования в редакции от {date}."
            pages = (PolicyPage(1, text),)
            policy = Policy("a" * 64, "probe.pdf", pages, extract_clause_fragments(pages, "a" * 64))
            rules = read_linked_rules(policy, {})
            if rules is None:
                parser.error(f"Нет локальной копии правил {insurer} от {date} с верной контрольной суммой.")
            for mode, query in (("document", "угон автомобиля"), ("profile", AUDIT_QUERIES["kasko"])):
                print(insurer, mode, check(policy, rules, mode, query), flush=True)


if __name__ == "__main__":
    main()
