import unittest
from dataclasses import replace
from unittest.mock import patch

import httpx

from policy_analysis.analysis import analyze, read_linked_rules
from policy_analysis.public_rules import exact_entry
from policy_analysis.registry import rule_reference
from test_retrieval import policy_with_pages


POLICY = "ПОЛИС КАСКО\nСтраховщик: СПАО «Ингосстрах»\nПрименяются правила страхования в редакции от 13.05.2025."


class PublicRulesTests(unittest.TestCase):
    def test_insurer_on_next_page_and_pdf_typography(self):
        policy = policy_with_pages(
            "Страховой полис ДМС\nПрименяются правила в редакции от 01.11.2019.",
            "Страховщик\u00a0— ООО«СОГАЗ‑ЖИЗНЬ»",
            "Страховщик: ООО «СОГАЗ-ЖИЗНЬ»",
        )
        entry = exact_entry(policy, "2019-11-01")
        self.assertEqual(entry.insurer, "СОГАЗ-ЖИЗНЬ")

    def test_conflicting_details_on_later_pages_block_download(self):
        with patch("policy_analysis.public_rules._download") as download:
            for appendix in (
                "Страховщик: Другая компания", "Страховщик — Другой",
                "Вид страхования: ОСАГО", "СТРАХОВОЙ ПОЛИС ДМС",
            ):
                with self.subTest(appendix=appendix):
                    self.assertIsNone(read_linked_rules(policy_with_pages(POLICY, appendix), {}))
            download.assert_not_called()

    def test_duplicate_registry_matches_are_ambiguous(self):
        policy = policy_with_pages(POLICY)
        entry = exact_entry(policy, "2025-05-13")
        with patch("policy_analysis.public_rules.load_registry", return_value={"a": entry, "b": entry}):
            self.assertIsNone(exact_entry(policy, "2025-05-13"))

    def test_edition_is_a_complete_date(self):
        for date in ("13.05.2025", "2025-05-13"):
            policy = policy_with_pages(POLICY.replace("13.05.2025", date))
            self.assertEqual(rule_reference(policy), (True, "2025-05-13"))
            self.assertEqual(exact_entry(policy, "2025-05-13").insurer, "Ингосстрах")

    def test_ambiguous_references_and_wrong_company_do_not_fetch(self):
        with patch("policy_analysis.public_rules._download") as download:
            for text in (
                POLICY + "\nПрименяются правила редакции 2024-01-01.",
                POLICY.replace("Ингосстрах", "Другой Ингосстрах"),
                POLICY.replace("КАСКО", "ОСАГО"),
                POLICY.replace("2025", "2024"),
            ):
                self.assertIsNone(read_linked_rules(policy_with_pages(text), {}))
            download.assert_not_called()

    def test_hash_mismatch_falls_back_to_attachment_request(self):
        policy = policy_with_pages(POLICY)
        with patch("policy_analysis.public_rules.httpx.stream") as stream, patch(
            "policy_analysis.analysis.read_uploaded_policy", return_value=policy
        ):
            response = httpx.Response(200, content=b"wrong", request=httpx.Request("GET", "https://example.org"))
            stream.return_value.__enter__.return_value = response
            result = analyze({"facts": "Угон", "event_id": "theft"}, object)
            self.assertTrue(result["requires_rules"])
            self.assertIn("2025-05-13", result["message"])
            stream.assert_called_once()

    def test_explicit_attachment_has_priority(self):
        policy = policy_with_pages(POLICY)
        entry = exact_entry(policy, "2025-05-13")
        attachment = replace(policy_with_pages("ПРАВИЛА СТРАХОВАНИЯ"), document_id=entry.sha256)
        with patch("policy_analysis.analysis.read_uploaded_policy", return_value=attachment), patch(
            "policy_analysis.public_rules._download"
        ) as download:
            self.assertIs(read_linked_rules(policy, {"rules_document": {}}), attachment)
            download.assert_not_called()

    def test_profile_has_verified_rules_source(self):
        policy = policy_with_pages(POLICY)
        entry = exact_entry(policy, "2025-05-13")
        rules = replace(policy_with_pages("ПРАВИЛА"), document_id=entry.sha256, source_url=entry.source)
        source = {"document_kind": "rules", "document_id": rules.document_id}
        card = {"status": "ok", "fields": [], "risks": [{"citations": [{"source": source}]}]}
        with patch("policy_analysis.analysis.read_uploaded_policy", return_value=policy), patch(
            "policy_analysis.public_rules._download", return_value=rules
        ) as download, patch("policy_analysis.analysis.profile", return_value=card) as profile:
            result = analyze({"mode": "profile"}, object)
            download.assert_called_once_with(entry.source, entry.sha256)
            self.assertIs(profile.call_args.args[1], rules)
            self.assertEqual(result["public_rules"]["pdf_url"], entry.source)
            self.assertEqual(source["pdf_url"], entry.source)
