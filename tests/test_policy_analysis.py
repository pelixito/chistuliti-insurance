import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from policy_analysis.agent.verdict_agent import run_agent
from policy_analysis.analysis import analyze
from policy_analysis.citations import attach_citations
from policy_analysis.retrieval import select_policy_clauses
from test_retrieval import policy_with_pages


class Model:
    def __init__(self, assessments):
        self.assessments = assessments

    def invoke(self, messages):
        data = json.loads(messages[-1].content)
        if "required_clause_indices" not in data:
            answer = {"status": "decided", "outcome": "payout", "clause_index": 0, "reason": "Покрытие найдено."}
        else:
            answer = {
                "facts": [
                    {"clause_index": index, "status": self.assessments[index], "fact": "Оценка условия."}
                    for index in data["required_clause_indices"]
                ],
                "reason": "Оценка завершена.",
            }
        return SimpleNamespace(content=json.dumps(answer, ensure_ascii=False))


class PolicyAnalysisTests(unittest.TestCase):
    def test_isolated_clause_number_starts_its_own_section(self):
        policy = policy_with_pages(
            "2.1. Покрывается ущерб от града при условии",
            "передачи акта осмотра.\n2.2.\nЕстественный износ не покрывается.",
        )
        self.assertEqual(
            [(part.source.page_number, part.source.clause_number) for part in policy.clause_fragments],
            [(1, "2.1"), (2, "2.1"), (2, "2.2")],
        )

    def test_new_paragraph_is_not_mislabeled_as_previous_clause(self):
        policy = policy_with_pages(
            "2.1. Покрывается ущерб от града.",
            "Страхователь обязан уведомить страховщика в течение суток.",
        )
        self.assertIsNone(policy.clause_fragments[-1].source.clause_number)

    def test_retrieves_list_and_general_exclusion(self):
        policy = policy_with_pages(
            "2.1. Покрываемые риски:\n— град;\n— удар молнии.\n"
            "5.1. Страховщик не выплачивает возмещение за повреждения во время соревнований."
        )
        clauses = select_policy_clauses(policy, "hail")
        self.assertEqual([(c["kind"], c["source"]["clause_number"]) for c in clauses], [
            ("coverage", "2.1"), ("exclusion", "5.1"),
        ])

    def test_confirmed_exclusion_determines_result(self):
        policy = policy_with_pages(
            "2.1. Покрывается ущерб от града.\n"
            "3.1. Не возмещаются повреждения во время соревнований."
        )
        clauses = select_policy_clauses(policy, "hail")
        result = run_agent("hail", "Град повредил машину на соревнованиях.", clauses, Model(["confirmed", "confirmed"]))
        self.assertEqual(result["verdict"]["outcome"], "denied")
        self.assertEqual(result["verdict"]["source"]["clause_number"], "3.1")

    def test_unknown_exclusion_requires_clarification(self):
        policy = policy_with_pages(
            "2.1. Покрывается ущерб от града.\n"
            "3.1. Не возмещаются повреждения во время соревнований."
        )
        clauses = select_policy_clauses(policy, "hail")
        result = run_agent("hail", "Град повредил машину.", clauses, Model(["confirmed", "unknown"]), ask_questions=True)
        self.assertEqual(result["status"], "insufficient_evidence")
        self.assertTrue(result["question"])

    def test_unconditional_deductible_boundaries(self):
        policy = policy_with_pages(
            "2.1. Покрывается ущерб от града.",
            "4.1. Безусловная франшиза составляет 15 000 руб.",
        )
        clauses = select_policy_clauses(policy, "hail")
        for amount, expected in [(10_000, "denied"), (15_000, "denied"), (40_000, "payout")]:
            with self.subTest(amount=amount):
                result = run_agent("hail", f"Машину побило градом, ущерб {amount} руб.", clauses, Model(["confirmed"]))
                self.assertEqual(result["verdict"]["outcome"], expected)
                if expected == "denied":
                    self.assertEqual(result["verdict"]["source"]["clause_number"], "4.1")

    def test_period_checks_known_date_and_asks_for_missing_date(self):
        policy = policy_with_pages(
            "1.1. Договор действует с 01.01.2026 по 31.12.2026.",
            "2.1. Покрывается ущерб от града.",
        )
        clauses = select_policy_clauses(policy, "hail")
        outside = run_agent("hail", "Град повредил машину. Дата события 01.01.2027.", clauses, Model(["confirmed"]))
        self.assertEqual(outside["verdict"]["outcome"], "denied")
        self.assertEqual(outside["verdict"]["source"]["page"], 1)
        outside = attach_citations({"clauses": clauses}, outside)
        self.assertEqual(outside["verdict"]["citations"][0]["source"]["clause_number"], "1.1")
        unknown = run_agent("hail", "Град повредил машину.", clauses, Model(["confirmed"]), ask_questions=True)
        self.assertEqual(unknown["status"], "insufficient_evidence")
        self.assertIn("дата", unknown["question"].lower())

    def test_missing_or_wrong_rules_prevent_verdict(self):
        policy = policy_with_pages("1. Применяются правила редакции 1.\n2. Угон покрывается.")
        different_rules = policy_with_pages("ПРАВИЛА КАСКО\nРедакция 2")
        payload = {"facts": "Автомобиль угнали.", "event_id": "theft"}
        for rules in [None, different_rules]:
            with self.subTest(rules=rules):
                request = {**payload, **({"rules_document": {}} if rules else {})}
                with patch("policy_analysis.analysis.read_uploaded_policy", side_effect=[policy, rules]):
                    result = analyze(request, lambda: Model(["confirmed"]))
                self.assertEqual(result["status"], "insufficient_evidence")
                self.assertIsNone(result["verdict"])

    def test_matching_rules_are_considered_and_cited(self):
        policy = policy_with_pages("1. Применяются правила редакции 1.\n2. Угон покрывается.")
        rules = policy_with_pages(
            "ПРАВИЛА КАСКО\nРедакция 1\n"
            "12.1. Угон не покрывается, если страховщику не переданы оба комплекта ключей."
        )
        with patch("policy_analysis.analysis.read_uploaded_policy", side_effect=[policy, rules]):
            result = analyze({
                "facts": "Автомобиль угнали. Страховщику не переданы оба комплекта ключей.",
                "event_id": "theft",
                "rules_document": {},
            }, lambda: Model(["confirmed", "confirmed"]))
        self.assertEqual(result["verdict"]["outcome"], "denied")
        source = result["verdict"]["citations"][0]["source"]
        self.assertEqual((source["document_kind"], source["clause_number"]), ("rules", "12.1"))
