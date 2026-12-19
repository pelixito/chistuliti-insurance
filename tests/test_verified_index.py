import unittest
from dataclasses import replace
from unittest.mock import patch

from policy_analysis.agent.rag import ranked_rule_fragments
from policy_analysis.agent.rule_pack import RuleLink
from policy_analysis.verified_index import EXTRA, verified_entries
from test_retrieval import policy_with_pages


class VerifiedIndexTests(unittest.TestCase):
    def setUp(self):
        self.links = {str(i): RuleLink(product=entry.insurance_type, digest=entry.sha256,
                                     name="rules.pdf", insurer=entry.insurer)
                      for i, entry in enumerate(EXTRA.values())}
        self.enterContext(patch("policy_analysis.agent.rule_pack.local_links", return_value=self.links))

    def test_only_pinned_rules_once(self):
        self.links["duplicate"] = self.links["0"]
        self.links["foreign"] = self.links["0"].model_copy(update={"digest": "a" * 64})
        self.assertEqual(verified_entries(), EXTRA)
        self.links.pop("1")
        with self.assertRaises(ValueError):
            verified_entries()

    def test_search_only_bound_digest_and_original_text(self):
        key, entry = next(iter(EXTRA.items()))
        rules = policy_with_pages("1. Условия страхования.")
        part = rules.clause_fragments[0]
        part = replace(part, source=replace(part.source, document_id=entry.sha256))
        rules = replace(rules, document_id=entry.sha256, clause_fragments=(part,))
        hit = {"source": {"registry_id": key, "edition": entry.edition, "kind": "rules",
                          "document_id": entry.sha256, "page": part.source.page_number,
                          "clause_number": part.source.clause_number}, "text": part.text}
        with patch("policy_analysis.rule_index.semantic_search", return_value=[hit]) as search:
            self.assertEqual(ranked_rule_fragments(rules, "условия"), {0: part})
            self.assertEqual(search.call_args.kwargs["registry_ids"], [key])
            hit["text"] = "подмена"
            self.assertEqual(ranked_rule_fragments(rules, "условия"), {})
            self.links.clear()
            search.reset_mock()
            self.assertEqual(ranked_rule_fragments(rules, "условия"), {})
            search.assert_not_called()
