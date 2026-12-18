import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from policy_analysis.rule_index import build_index, semantic_search
from test_rules_search import document


class HybridSearchTests(unittest.TestCase):
    def test_exact_phrase_terms_and_clause_ranking(self):
        policy = document("rules.pdf", "a" * 64, (
            "2.1. Срок и размер выплаты.\n"
            "2.10. Срок выплаты при угоне автомобиля.\n"
            "3.1. Застрахованы зеркала и фары."
        ))
        entry = {"source": "rules.pdf", "insurer": "Тест", "insurance_type": "kasko",
                 "kind": "rules", "edition": "1"}
        with TemporaryDirectory() as folder:
            root = Path(folder)
            registry = root / "registry.json"
            registry.write_text(json.dumps({"rules": entry}), encoding="utf-8")
            with patch("policy_analysis.rule_index.load_document", return_value=policy):
                build_index(registry, root)
            self.assertEqual(semantic_search(root, "п. 2.11"), [])
            for query, number in (
                ("СРОК выплаты", "2.10"),
                ("п. 2.1 срок выплаты", "2.1"),
                ("пункт 3.1", "3.1"),
                ("2.10", "2.10"),
                ("фары зеркала", "3.1"),
                ("машину украли", "2.10"),
            ):
                with self.subTest(query=query):
                    hit, = semantic_search(root, query, limit=1)
                    self.assertEqual(hit["source"]["clause_number"], number)
                    self.assertIn(hit["text"], policy.pages[0].text)
                    self.assertTrue(0 <= hit["distance"] <= 1)
