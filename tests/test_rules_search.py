import json
import unittest
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from policy_analysis.clause_references import extract_clause_fragments
from policy_analysis.models import Policy, PolicyPage
from policy_analysis.rule_index import build_index, semantic_search


def document(filename, document_id, text):
    pages = (PolicyPage(1, text),)
    return Policy(document_id, filename, pages, extract_clause_fragments(pages, document_id))


@unittest.skipUnless(find_spec("chromadb"), "Установите .[search] для проверки ChromaDB")
class RulesSearchTests(unittest.TestCase):
    def test_public_search_filters_out_private_policies_and_keeps_source(self):
        rules = document("rules.pdf", "a" * 64, "2. Угон автомобиля покрывается.")
        policy = document("policy.pdf", "b" * 64, "Угон автомобиля покрывается без франшизы.")
        entry = {"insurer": "Тест", "insurance_type": "kasko", "edition": "1"}
        entries = {
            "rules": {**entry, "kind": "rules", "source": "rules.pdf"},
            "private": {**entry, "kind": "policy", "source": "policy.pdf"},
        }
        with TemporaryDirectory() as folder:
            root = Path(folder)
            catalog = root / "registry.json"
            catalog.write_text(json.dumps(entries), encoding="utf-8")
            with patch("policy_analysis.rule_index.load_document", side_effect=[rules, policy]):
                build_index(catalog, root / "index")
            result, = semantic_search(
                root / "index", "машину украли", document_kind="rules", insurance_type="kasko",
            )
        self.assertIn(result["text"], rules.pages[0].text)
        self.assertEqual(result["source"]["registry_id"], "rules")
        self.assertEqual(result["source"]["page"], 1)
        self.assertEqual(result["source"]["clause_number"], "2")


class IndexCompatibilityTests(unittest.TestCase):
    def test_old_snapshot_requires_rebuild_before_search(self):
        with TemporaryDirectory() as folder:
            index = Path(folder)
            (index / "active-corpus.json").write_text(
                '{"collection":"old","embedding_fingerprint":"old"}', encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "Пересоберите индекс"):
                semantic_search(index, "угон", document_kind="rules")
