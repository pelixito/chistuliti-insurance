import os
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from policy_analysis.agent.index_context import current_index, using_index
from policy_analysis.analysis import read_linked_rules
from policy_analysis.public_rules import exact_entry
from test_public_rules import POLICY
from test_retrieval import policy_with_pages


class AgentIndexContextTests(unittest.TestCase):
    @patch.dict(os.environ, {"INSURANCE_DOCUMENTS_ROOT": "examples"})
    def test_unrecognized_corpus_path_cannot_fall_back_to_url(self):
        policy = policy_with_pages(POLICY)
        entry = exact_entry(policy, "2025-05-13")
        nested = entry.model_copy(update={"source": entry.source.replace("/kasko/", "/kasko/extra/")})
        with patch("policy_analysis.public_rules.exact_entry", return_value=nested), patch(
            "policy_analysis.registry.read_policy_pdf", side_effect=ValueError
        ) as read:
            self.assertIsNone(read_linked_rules(policy, {}))
            read.assert_not_called()

    def test_request_path_is_restored_even_on_error(self):
        default = current_index()
        with using_index(Path("first")):
            with self.assertRaises(RuntimeError), using_index(Path("second")):
                self.assertEqual(current_index(), Path("second"))
                raise RuntimeError
            self.assertEqual(current_index(), Path("first"))
        self.assertEqual(current_index(), default)

    @patch.dict(os.environ, {"INSURANCE_DOCUMENTS_ROOT": "examples"})
    def test_local_copy_and_edition_come_from_registry(self):
        policy = policy_with_pages(POLICY)
        entry = exact_entry(policy, "2025-05-13")
        rules = replace(policy_with_pages("правила"), document_id=entry.sha256, source_url=entry.source)
        with patch("policy_analysis.public_rules.load_document", return_value=rules) as load, patch(
            "policy_analysis.public_rules._download"
        ) as download:
            self.assertIs(read_linked_rules(policy, {}), rules)
            self.assertEqual(load.call_args.args[1], entry)
            self.assertEqual(load.call_args.kwargs["documents_root"], Path("examples"))
            other = policy_with_pages(POLICY.replace("2025", "2024"))
            self.assertIsNone(read_linked_rules(other, {}))
            self.assertEqual(load.call_count, 1)
            download.assert_not_called()

    @patch.dict(os.environ, {"INSURANCE_DOCUMENTS_ROOT": "missing"})
    def test_explicit_local_mode_never_uses_network(self):
        with patch("policy_analysis.public_rules._download") as download:
            self.assertIsNone(read_linked_rules(policy_with_pages(POLICY), {}))
            download.assert_not_called()
