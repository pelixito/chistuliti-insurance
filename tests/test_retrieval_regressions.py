import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch

from policy_analysis.clause_references import extract_clause_fragments
from policy_analysis.models import Policy, PolicyPage
from policy_analysis.pdf_ingestion import read_policy_pdf
from policy_analysis.registry import RegisteredDocument
from policy_analysis.retrieval import select_policy_clauses, select_registered_clauses
from policy_analysis.rule_index import build_index
from policy_analysis.semantic_features import embed


def policy_from_pages(*texts):
    document_id = "a" * 64
    pages = tuple(PolicyPage(number, text) for number, text in enumerate(texts, 1))
    return Policy(document_id, "policy.pdf", pages, extract_clause_fragments(pages, document_id))


class RetrievalRegressions(unittest.TestCase):
    def test_general_exclusion_is_sent_alongside_hail_coverage(self):
        policy = policy_from_pages(
            "2.1. Покрывается ущерб от града.",
            "5.1. Не возмещаются повреждения, возникшие во время соревнований.",
        )
        coverage, exclusion = select_policy_clauses(policy, "hail")
        self.assertEqual(coverage["kind"], "coverage")
        self.assertEqual(exclusion["kind"], "exclusion")
        self.assertEqual(exclusion["source"]["page"], 2)
        self.assertEqual(exclusion["source"]["clause_number"], "5.1")
        self.assertIn("во время соревнований", exclusion["quote"])

    def test_exclusion_for_another_event_does_not_replace_hail_coverage(self):
        policy = policy_from_pages(
            "2. Покрывается ущерб от града. Естественный износ не покрывается."
        )
        hail, = select_policy_clauses(policy, "hail")
        wear, = select_policy_clauses(policy, "wear")
        self.assertEqual((hail["kind"], hail["quote"]),
                         ("coverage", "Покрывается ущерб от града."))
        self.assertEqual((wear["kind"], wear["quote"]),
                         ("exclusion", "Естественный износ не покрывается."))
        self.assertEqual(hail["source"]["clause_number"], "2")

    def test_standalone_deductible_keeps_its_own_citation(self):
        policy = policy_from_pages(
            "2.1. Покрывается ущерб от града.",
            "4.1. Франшиза составляет 15 000 руб.",
        )
        coverage, = select_policy_clauses(policy, "hail")
        self.assertEqual(coverage["deductible_rub"], 15000)
        evidence, = coverage["supporting_quotes"]
        self.assertIn(evidence["quote"], policy.pages[1].text)
        self.assertEqual(evidence["source"]["page"], 2)
        self.assertEqual(evidence["source"]["clause_number"], "4.1")

    def test_event_specific_deductible_takes_precedence(self):
        policy = policy_from_pages(
            "2.1. Покрывается ущерб от града. Франшиза 10 000 руб.\n"
            "4.1. Общая франшиза составляет 15 000 руб."
        )
        coverage, = select_policy_clauses(policy, "hail")
        self.assertEqual(coverage["deductible_rub"], 10000)
        self.assertEqual(coverage["supporting_quotes"], [])

    def test_mixed_clause_keeps_the_amounts_and_context_for_selected_rule(self):
        policy = policy_from_pages(
            "2. Покрывается ущерб от града. Требуется акт осмотра. "
            "Франшиза 15 000 руб. Естественный износ не покрывается."
        )
        coverage, = select_policy_clauses(policy, "hail")
        self.assertEqual(coverage["deductible_rub"], 15000)
        self.assertEqual([item["quote"] for item in coverage["supporting_quotes"]],
                         ["Требуется акт осмотра.", "Франшиза 15 000 руб."])

    def test_conflicting_general_deductibles_remain_unknown(self):
        policy = policy_from_pages(
            "2.1. Покрывается ущерб от града.\n"
            "4.1. Общая франшиза составляет 15 000 руб.\n"
            "4.2. Общая франшиза составляет 10 000 руб."
        )
        coverage, = select_policy_clauses(policy, "hail")
        self.assertIsNone(coverage["deductible_rub"])

    def test_rgs_theft_uses_relevant_sentence_in_integration(self):
        path = Path(__file__).resolve().parents[1] / "kasko/filled/kasko-rosgosstrakh.pdf"
        coverage, = select_policy_clauses(read_policy_pdf(path), "theft")
        self.assertEqual(coverage["kind"], "coverage")
        self.assertEqual(coverage["source"]["page"], 1)
        self.assertEqual(coverage["source"]["clause_number"], "2")
        self.assertEqual(" ".join(coverage["quote"].split()),
                         "Хищением признаётся утрата вследствие кражи, грабежа, разбоя или угона.")

    def test_search_can_add_broad_coverage_for_hail(self):
        policy = policy_from_pages("2.1. Покрывается ущерб от стихийных бедствий.")
        fragment, = policy.clause_fragments
        registry = {"sample": RegisteredDocument(
            source="policy.pdf", insurer="Test", insurance_type="kasko",
            kind="policy", edition="Test",
        )}
        hit = {"text": fragment.text, "source": {"page": 1, "document_id": policy.document_id}}
        with patch("policy_analysis.retrieval.load_document", return_value=policy), patch(
            "policy_analysis.retrieval.semantic_search", return_value=[hit]
        ):
            clauses, message = select_registered_clauses(
                Path("."), registry, "sample", "hail", index_dir=Path("index")
            )
        self.assertIsNone(message)
        coverage, = clauses
        self.assertEqual((coverage["kind"], coverage["quote"]), ("coverage", fragment.text))

    def test_indexed_hail_context_ranks_above_unrelated_text(self):
        query = embed("Град")
        weather = embed("Стихийные бедствия")
        unrelated = embed("Срок страхования")
        self.assertGreater(
            sum(a * b for a, b in zip(query, weather)),
            sum(a * b for a, b in zip(query, unrelated)) + 0.5,
        )

    def test_index_snapshot_changes_when_equal_count_fragments_change(self):
        original = policy_from_pages("2.1. Покрывается ущерб от града.")
        updated = policy_from_pages("2.1. Покрывается ущерб от стихийных бедствий.")
        entry = RegisteredDocument(
            source="policy.pdf", insurer="Test", insurance_type="kasko",
            kind="policy", edition="Test",
        )
        client = MagicMock()
        client.__enter__.return_value.get_or_create_collection.return_value.count.return_value = 1
        with TemporaryDirectory() as folder, patch(
            "policy_analysis.rule_index._client", return_value=client
        ), patch("policy_analysis.rule_index.load_registry", return_value={"sample": entry}), patch(
            "policy_analysis.rule_index.load_document", side_effect=[original, updated]
        ):
            directory = Path(folder)
            first = build_index(directory / "registry.json", directory)
            second = build_index(directory / "registry.json", directory)
        self.assertEqual(first["fragments"], second["fragments"])
        self.assertNotEqual(first["collection"], second["collection"])
