import json
import unittest
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from policy_analysis.clause_references import extract_clause_fragments
from policy_analysis.models import Policy, PolicyPage
from policy_analysis.registry import find_registered_rules, rule_reference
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


class RegistryBindingTests(unittest.TestCase):
    def test_exact_registry_identity_and_ambiguous_editions(self):
        entry = {"source": "https://example.test/rules.pdf", "insurer": "Страховщик А", "insurance_type": "kasko",
                 "kind": "rules", "edition": "2025-05-13", "title": "страхования автомобиля", "sha256": "a" * 64}
        policy = document("contract.pdf", "b" * 64,
                          "Страховщик: АО «Страховщик А».\n1. Договор заключён на основании Правил страхования автомобиля от 13.05.2025.")
        self.assertEqual(rule_reference(policy), (True, "2025-05-13"))
        with TemporaryDirectory() as directory:
            path = Path(directory) / "registry.json"
            path.write_text(json.dumps({"a": entry}), encoding="utf-8")
            with patch("policy_analysis.registry._read_pinned_rules") as download:
                self.assertIsNone(find_registered_rules(policy, "2025-05-14", path))
                download.assert_not_called()
                self.assertIs(find_registered_rules(policy, "2025-05-13", path), download.return_value)
                download.assert_called_once_with(entry["source"], entry["sha256"])
            path.write_text(json.dumps({"a": entry, "duplicate": {**entry, "source": "https://example.test/other.pdf"}}),
                            encoding="utf-8")
            with patch("policy_analysis.registry._read_pinned_rules") as download:
                self.assertIsNone(find_registered_rules(policy, "2025-05-13", path))
                download.assert_not_called()


class IndexCompatibilityTests(unittest.TestCase):
    def test_old_snapshot_requires_rebuild_before_search(self):
        with TemporaryDirectory() as folder:
            index = Path(folder)
            (index / "active-corpus.json").write_text(
                '{"collection":"old","embedding_fingerprint":"old"}', encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "Пересоберите индекс"):
                semantic_search(index, "угон", document_kind="rules")
