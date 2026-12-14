import json
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from policy_analysis.agent.index_context import using_index
from policy_analysis.agent.rag import ranked_rule_fragments
from policy_analysis.document_questions import _ranked_fragments, answer_document_question
from policy_analysis.rule_index import build_index, semantic_search
from test_retrieval import policy_with_pages


class AgentRagTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.index = root / "custom-index"
        self.enterContext(using_index(self.index))
        self.enterContext(patch("policy_analysis.agent.rag.RESOURCE_ROOT", root))
        self.search = self.enterContext(patch("policy_analysis.rule_index.semantic_search"))
        self.registry = root / "examples" / "public-rules" / "registry.json"
        self.registry.parent.mkdir(parents=True)
        self.rules = policy_with_pages("1. Условия страхования.", "2. Ремонт на СТО.")
        self.entry = {"source": "rules.pdf", "insurer": "Тест", "insurance_type": "kasko",
                      "kind": "rules", "edition": "1", "sha256": self.rules.document_id}
        self.write_entries({"linked": self.entry,
                            "other": {**self.entry, "sha256": "b" * 64},
                            "private": {**self.entry, "kind": "policy"}})

    def write_entries(self, entries):
        self.registry.write_text(json.dumps(entries), encoding="utf-8")

    def hit(self, index, **metadata):
        fragment = self.rules.clause_fragments[index]
        return {"text": fragment.text, "source": {
            "registry_id": "linked", "document_id": self.rules.document_id, "edition": "1",
            "kind": "rules", "page": fragment.source.page_number,
            "clause_number": fragment.source.clause_number, **metadata}}

    def test_only_linked_original_fragments_in_search_order(self):
        self.search.return_value = [self.hit(1), self.hit(1), self.hit(0)]
        result = ranked_rule_fragments(self.rules, "ремонт")
        self.search.assert_called_once_with(self.index, "ремонт", registry_ids=["linked"],
                                            document_kind="rules", limit=5)
        self.assertEqual(list(result), [1, 0])
        self.assertIs(result[1], self.rules.clause_fragments[1])
        self.assertEqual(list(ranked_rule_fragments(self.rules, "ремонт", limit=1)), [1])

    def test_rejects_stale_or_foreign_hits(self):
        self.search.return_value = [
            self.hit(0, registry_id="other"), self.hit(0, document_id="b" * 64),
            self.hit(0, kind="policy"), self.hit(0, edition="2"), self.hit(0, page=2),
            self.hit(0, clause_number="2"), {**self.hit(0), "text": "Иная формулировка."},
            self.hit(0, page=True), {"source": None},
        ]
        self.assertEqual(ranked_rule_fragments(self.rules, "ремонт"), {})

    def test_rejects_foreign_fragment_source_in_local_document(self):
        fragment = self.rules.clause_fragments[0]
        foreign = replace(fragment, source=replace(fragment.source, document_id="b" * 64))
        self.search.return_value = [self.hit(0)]
        self.assertEqual(ranked_rule_fragments(replace(self.rules, clause_fragments=(foreign,)), "ремонт"), {})

    def test_no_search_without_linked_known_unambiguous_rules(self):
        self.assertEqual(ranked_rule_fragments(None, "ремонт"), {})
        self.assertEqual(ranked_rule_fragments(replace(self.rules, document_id="c" * 64), "ремонт"), {})
        self.write_entries({"one": self.entry, "two": {**self.entry, "edition": "2"}})
        self.assertEqual(ranked_rule_fragments(self.rules, "ремонт"), {})
        self.registry.unlink()
        self.assertEqual(ranked_rule_fragments(self.rules, "ремонт"), {})
        self.search.assert_not_called()

    def test_index_is_resolved_for_each_search(self):
        self.search.return_value = [self.hit(1)]
        for directory in (self.index, self.index.parent / "other-index"):
            with using_index(directory):
                self.assertEqual(list(ranked_rule_fragments(self.rules, "ремонт")), [1])
                self.assertEqual(self.search.call_args.args[0], directory)

    def test_real_local_index_before_and_after_build_without_network(self):
        self.search.side_effect = semantic_search
        self.write_entries({"linked": self.entry})
        self.assertEqual(ranked_rule_fragments(self.rules, "пункт 2"), {})
        with patch("policy_analysis.rule_index.load_document", return_value=self.rules):
            build_index(self.registry, self.index)
        self.assertEqual(ranked_rule_fragments(self.rules, "пункт 2"), {1: self.rules.clause_fragments[1]})

    def test_no_hits_from_unpinned_registry_entry(self):
        self.write_entries({"linked": {**self.entry, "sha256": None}})
        self.assertEqual(ranked_rule_fragments(self.rules, "ремонт"), {})
        self.search.assert_not_called()

    def ask(self, query):
        policy = policy_with_pages("1. Полис КАСКО.")
        passages = []

        def invoke(messages):
            if "черновик" in messages[0].content:
                return SimpleNamespace(content='{"approved":true}')
            passages.extend(json.loads(messages[-1].content)["passages"])
            hit = next(p for p in passages if "Ремонт на СТО" in p["text"])
            return SimpleNamespace(content=json.dumps({"status": "answered", "answer": "Ремонт на СТО.",
                "citations": [{"index": hit["index"], "quote": "Ремонт на СТО."}]}))

        result = answer_document_question(policy, query, SimpleNamespace(invoke=invoke), rules=self.rules)
        self.assertEqual(result["status"], "answered")
        source = result["citations"][0]["source"]
        self.assertEqual((source["document_kind"], source["page"], source["clause_number"]),
                         ("rules", len(self.rules.pages), str(len(self.rules.pages))))
        self.assertEqual([p["text"] for p in passages if p["kind"] == "policy"],
                         [fragment.text for fragment in policy.clause_fragments])
        return [p for p in passages if p["kind"] == "rules"]

    def test_document_uses_search_hit_and_original_context_within_budget(self):
        query = "Условия страхования"
        self.rules = policy_with_pages(*(f"{i}. Условия страхования. " + "условие " * 76
                                         for i in range(1, 24)), "24. Ремонт на СТО.")
        self.assertNotIn(23, _ranked_fragments(self.rules, query))
        self.search.return_value = [self.hit(23), self.hit(23)]
        selected = self.ask(query)
        self.assertGreater(len(selected), 1)
        self.assertLessEqual(len(selected), 20)
        self.assertLessEqual(sum(len(p["text"]) for p in selected), 12_000)
        self.assertEqual(len(selected), len({p["index"] for p in selected}))

    def test_search_error_keeps_regular_document_answer(self):
        for error in (OSError(), ValueError()):
            with self.subTest(error=error):
                self.search.side_effect = error
                self.assertEqual(len(self.ask("ремонт")), 2)
