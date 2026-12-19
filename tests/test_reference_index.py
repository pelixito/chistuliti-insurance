import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from policy_analysis.reference_index import build_examples, search_examples


def sample(key, product, text):
    return SimpleNamespace(key=key, product=product, url="https://example.org/doc.pdf",
                           kind="Форма", pages="4-5", data=key.encode(), text_pages=["", text])


class ReferenceTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.docs = [sample("a", "kasko", "Франшиза при угоне автомобиля. " * 40),
                     sample("b", "dms", "Госпитализация в клинику при заболевании. " * 6)]

    def test_examples(self):
        self.assertEqual(search_examples(self.root)["documents"], 0)
        build_examples(self.docs, self.root, require_chroma=False)
        stats = search_examples(self.root)
        self.assertEqual((stats["documents"], stats["sources"], stats["results"]), (2, 1, []))
        result = search_examples(self.root, "угон", "kasko")
        self.assertEqual(len(result["results"]), 1)
        hit = result["results"][0]
        self.assertEqual((hit["page"], hit["pages"], hit["key"]), (2, "4-5", "a"))
        self.assertEqual(hit["url"], self.docs[0].url)
        self.assertIn(hit["text"], self.docs[0].text_pages[1])
        self.assertFalse(search_examples(self.root, "угон", "osago")["results"])
        with self.assertRaises(ValueError):
            search_examples(self.root, "угон", "bad")
        with self.assertRaises(ValueError):
            search_examples(self.root, "я" * 401)

    def test_failure_does_not_activate_partial_collection(self):
        build_examples(self.docs, self.root, require_chroma=False)
        with patch("policy_analysis.chroma_index.import_records", side_effect=ValueError):
            with self.assertRaises(ValueError):
                build_examples(self.docs[:1], self.root)
        self.assertEqual(search_examples(self.root)["documents"], 2)
