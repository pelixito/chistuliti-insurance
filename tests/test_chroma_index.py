import importlib.util
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from policy_analysis.rule_index import build_index, import_chroma, semantic_search
from policy_analysis.web import search_rules
from test_rules_search import document


@unittest.skipUnless(importlib.util.find_spec("chromadb"), "Требуются зависимости поиска ChromaDB")
class ChromaIndexTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.index = root / "index"
        self.registry = root / "registry.json"
        self.entries = {
            "current": {"insurer": "Тест", "kind": "rules", "edition": "2025-01-01"},
            "old": {"insurer": "Тест", "kind": "rules", "edition": "2024-01-01"},
            "other": {"insurer": "Другой", "kind": "rules", "edition": "2025-01-01"},
            "private": {"insurer": "Тест", "kind": "policy", "edition": "2025-01-01"},
        }
        self.registry.write_text(json.dumps({
            name: {**entry, "source": name + ".pdf", "insurance_type": "kasko"}
            for name, entry in self.entries.items()
        }), encoding="utf-8")
        self.policy = document(
            "current.pdf", "a" * 64, "2.1. Угон автомобиля покрывается.\n2.10. Хищение колёс исключено.",
        )
        self.documents = [self.policy] + [
            document(name + ".pdf", key * 64, "2.1. Угон автомобиля покрывается.")
            for name, key in zip(("old", "other", "private"), "bcd", strict=True)
        ]
        with patch("policy_analysis.rule_index.load_document", side_effect=self.documents):
            self.snapshot = build_index(self.registry, self.index)
        self.chroma = import_chroma(self.index)

    def test_api_uses_reopened_chroma_and_all_source_filters(self):
        # A functioning Chroma snapshot must answer independently of the JSONL file.
        jsonl = self.index / (self.snapshot["collection"] + ".jsonl")
        jsonl.rename(jsonl.with_suffix(".backup"))
        with self.assertLogs("policy_analysis.rule_index", level="INFO") as logs:
            hit, = search_rules({
                "query": "п. 2.1", "insurance_type": "kasko", "insurer": "АО «Тест»",
                "registry_ids": ["current", "old", "other", "private"],
                "document_ids": ["a" * 64, "b" * 64, "c" * 64, "d" * 64],
                "edition": "2025-01-01",
            }, self.index)
        self.assertIn("ChromaDB", logs.output[0])
        self.assertEqual(hit["source"]["registry_id"], "current")
        self.assertEqual(hit["source"]["document_id"], self.policy.document_id)
        self.assertEqual(hit["source"]["edition"], "2025-01-01")
        self.assertEqual(hit["source"]["clause_number"], "2.1")
        self.assertEqual(hit["source"]["page"], 1)
        self.assertIn(hit["text"], self.policy.pages[0].text)
        self.assertEqual(semantic_search(
            self.index, "угон автомобиля", document_ids=[self.policy.document_id],
            edition="2024-01-01",
        ), [])
        self.assertEqual(semantic_search(self.index, "п. 2.11"), [])
        semantic, = semantic_search(
            self.index, "машину украли", registry_ids=["current"], limit=1,
        )
        self.assertEqual(semantic["source"]["clause_number"], "2.1")

    def test_rebuilt_snapshot_without_chroma_falls_back_to_jsonl(self):
        replacement = document("replacement.pdf", "e" * 64, "3.1. Угон автомобиля покрывается.")
        with patch("policy_analysis.rule_index.load_document",
                   side_effect=[replacement, *self.documents[1:]]):
            new_snapshot = build_index(self.registry, self.index)
        self.assertNotEqual(new_snapshot["collection"], self.snapshot["collection"])
        with self.assertLogs("policy_analysis.rule_index", level="INFO") as logs:
            hit, = semantic_search(self.index, "п. 3.1", registry_ids=["current"])
        self.assertIn("JSONL v2", " ".join(logs.output))
        self.assertEqual(hit["source"]["document_id"], replacement.document_id)
        self.assertEqual(hit["source"]["clause_number"], "3.1")
