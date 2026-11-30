import json
import unittest
from pathlib import Path

from pydantic import TypeAdapter, ValidationError

from policy_analysis.clause_references import extract_clause_fragments
from policy_analysis.models import PolicyAnalysis, PolicyPage

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "policy-analysis.json"


class ContractTests(unittest.TestCase):
    def setUp(self) -> None:
        self.example = EXAMPLE.read_text(encoding="utf-8")
        self.adapter = TypeAdapter(PolicyAnalysis)

    def test_validates_all_models_on_one_example(self) -> None:
        analysis = self.adapter.validate_json(self.example)
        self.assertEqual(self.adapter.validate_json(self.adapter.dump_json(analysis)), analysis)
        policy = analysis.policy
        self.assertEqual(
            extract_clause_fragments(policy.pages, policy.document_id),
            policy.clause_fragments,
        )
        verdict = analysis.verdict
        assert verdict is not None
        for item in (*analysis.clauses, verdict):
            matching_fragments = [
                fragment.text for fragment in policy.clause_fragments
                if fragment.source == item.source
            ]
            self.assertTrue(any(item.quote in text for text in matching_fragments))
        self.assertEqual(analysis.clauses[0].limit, 100_000)
        self.assertEqual(verdict.outcome, "выплата")

    def test_rejects_bad_clause_reference_and_verdict(self) -> None:
        example = json.loads(self.example)
        example["clauses"][0]["source"]["page_number"] = 0
        example["verdict"]["outcome"] = "unknown"
        with self.assertRaises(ValidationError) as error:
            self.adapter.validate_json(json.dumps(example))
        self.assertEqual(
            {item["loc"] for item in error.exception.errors()},
            {("clauses", 0, "source", "page_number"), ("verdict", "outcome")},
        )

    def test_accepts_older_policy_json_and_missing_verdict(self) -> None:
        example = json.loads(self.example)
        del example["policy"]["clause_fragments"]
        example["verdict"] = None
        analysis = self.adapter.validate_json(json.dumps(example))
        self.assertEqual(analysis.policy.clause_fragments, ())
        self.assertIsNone(analysis.verdict)

    def test_recognizes_russian_clause_labels(self) -> None:
        page = PolicyPage(1, "Пункт\u00a04.1. Условия\nп. 5 Лимит\n6) Исключения")
        fragments = extract_clause_fragments((page,), "a" * 64)
        self.assertEqual(
            [fragment.source.clause_number for fragment in fragments], ["4.1", "5", "6"]
        )
