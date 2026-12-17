import json
import unittest
from types import SimpleNamespace
from checks.agent_rag_probe import CitationModel
from policy_analysis.agent.review import verify_profile_rows


class ProbeReview(unittest.TestCase):
    def test_per_row_review(self):
        model = CitationModel(SimpleNamespace(text="Пункт об угоне."))
        quote = {"kind": "rules", "text": model.hit.text}
        rows = [{"id": "R1", "quotes": [quote]}, {"id": "R2", "quotes": []}]
        self.assertEqual(verify_profile_rows(model, rows, passages=[quote]), {"R1"})
        self.assertFalse(verify_profile_rows(model, rows, passages=[]))
