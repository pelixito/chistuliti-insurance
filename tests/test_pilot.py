import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from urllib.error import URLError
from unittest.mock import patch

from policy_analysis.clause_references import extract_clause_fragments
from policy_analysis.lookup import find_fragments
from policy_analysis.models import PolicyPage
from policy_analysis.pdf_ingestion import PdfInputError, read_policy_pdf
from policy_analysis.retrieval import prepare_agent_input

PILOT = Path(__file__).resolve().parents[1] / "examples" / "pilot"
DOCUMENT_ID = "a" * 64


class PilotTests(unittest.TestCase):
    def test_unnumbered_paragraphs_and_exact_citations(self):
        pages = (
            PolicyPage(1, "ПОКРЫТИЕ\n\nУгон покрывается.\n\nЗащита действует, если"),
            PolicyPage(2, "переданы оба ключа.\n\n3.1. Износ исключён."),
        )
        fragments = extract_clause_fragments(pages, DOCUMENT_ID)
        by_text = {item.text: item for item in fragments}
        self.assertIsNone(by_text["Угон покрывается."].source.clause_number)
        first = by_text["Защита действует, если"]
        second = by_text["переданы оба ключа."]
        self.assertIsNotNone(first.section_id)
        self.assertEqual(first.section_id, second.section_id)
        self.assertEqual(second.source.page_number, 2)
        for fragment in fragments:
            self.assertIn(fragment.text, pages[fragment.source.page_number - 1].text)

    def test_long_section_is_split_at_sentences_with_same_section_id(self):
        first = "Условие действует " + "для договора " * 51 + "весь год."
        second = "Данное условие " + "может применяться " * 39 + "в течение года."
        page = PolicyPage(1, f"2.1. {first} {second}")
        fragments = extract_clause_fragments((page,), DOCUMENT_ID)
        self.assertEqual([x.text for x in fragments], [f"2.1. {first}", second])
        self.assertEqual([x.source.clause_number for x in fragments], ["2.1", "2.1"])
        self.assertEqual(fragments[0].section_id, fragments[1].section_id)

    def test_policy_plus_rules_feed_existing_agent_contract(self):
        result = prepare_agent_input(PILOT / "registry.json", "kasko-policy", "theft", "Ключи не переданы.")
        self.assertEqual(result["status"], "ready")
        self.assertEqual([clause["kind"] for clause in result["clauses"]], ["coverage", "exclusion"])
        coverage, exclusion = result["clauses"]
        self.assertEqual(coverage["source"]["page"], 1)
        self.assertIsNone(coverage["source"]["clause_number"])
        self.assertEqual(coverage["supporting_quotes"][0]["source"]["page"], 2)
        self.assertEqual(exclusion["source"]["page"], 12)
        self.assertNotEqual(coverage["source"]["document_id"], exclusion["source"]["document_id"])
        self.assertEqual(coverage["limit_rub"], 900_000)

    def test_missing_edition_is_insufficient_evidence(self):
        result = prepare_agent_input(PILOT / "registry.json", "kasko-no-rules", "theft", "Автомобиль угнали.")
        self.assertEqual(result["status"], "insufficient_evidence")
        self.assertIn("kasko-rules-missing", result["message"])
        self.assertEqual(result["clauses"], [])

    def registry_variant(self, directory, **changes):
        registry = json.loads((PILOT / "registry.json").read_text(encoding="utf-8"))
        for entry in registry.values():
            entry["source"] = str(PILOT / entry["source"])
        registry["kasko-rules-v1"].update(changes)
        path = Path(directory) / "registry.json"
        return path, registry

    def test_policy_override_skips_only_the_marked_rules_clause(self):
        with tempfile.TemporaryDirectory() as folder:
            path, registry = self.registry_variant(folder)
            registry["kasko-policy"]["overrides"] = {"kasko-rules-v1": ["12.1"]}
            path.write_text(json.dumps(registry), encoding="utf-8")
            result = prepare_agent_input(path, "kasko-policy", "theft", "Ключи переданы.")
        self.assertEqual([clause["kind"] for clause in result["clauses"]], ["coverage"])

    def test_rules_pdf_missing_from_disk_is_insufficient_evidence(self):
        with tempfile.TemporaryDirectory() as folder:
            path, registry = self.registry_variant(folder, source="missing.pdf")
            path.write_text(json.dumps(registry), encoding="utf-8")
            result = prepare_agent_input(path, "kasko-policy", "theft", "Автомобиль угнали.")
        self.assertEqual(result["status"], "insufficient_evidence")
        self.assertIn("kasko-rules-v1", result["message"])

    def test_unrelated_rules_are_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            path, registry = self.registry_variant(folder, insurer="Другая компания")
            path.write_text(json.dumps(registry), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "страховщик"):
                prepare_agent_input(path, "kasko-policy", "theft", "Автомобиль угнали.")

    def test_lookup_ranks_phrase_and_returns_pdf_source(self):
        policy = read_policy_pdf(PILOT / "kasko-rules-v1.pdf")
        result = find_fragments(policy, "угон ключей", limit=1)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0].source.page_number, 12)
        self.assertEqual(result[0].source.document_id, policy.document_id)

    def test_url_and_local_file_produce_same_pages_and_sha(self):
        pdf = PILOT / "kasko-policy.pdf"
        url = "https://example.com/kasko-policy.pdf"
        with patch("policy_analysis.pdf_ingestion.urlopen") as open_url:
            open_url.return_value.__enter__.return_value.read.return_value = pdf.read_bytes()
            from_url = read_policy_pdf(url)
        local = read_policy_pdf(pdf)
        self.assertEqual(from_url.document_id, local.document_id)
        self.assertEqual(from_url.pages, local.pages)
        self.assertEqual(from_url.source_url, url)

    def test_url_network_errors_are_pdf_errors(self):
        with patch("policy_analysis.pdf_ingestion.urlopen", side_effect=URLError("offline")):
            with self.assertRaisesRegex(PdfInputError, "скачать"):
                read_policy_pdf("https://example.org/policy.pdf")

    def test_retrieval_cli_emits_one_json(self):
        run = subprocess.run(
            [sys.executable, "-m", "policy_analysis.retrieve", str(PILOT / "registry.json"),
             "kasko-policy", "theft", "Ключи не переданы."],
            capture_output=True, text=True, check=True,
        )
        self.assertEqual(json.loads(run.stdout)["status"], "ready")


if __name__ == "__main__":
    unittest.main()
