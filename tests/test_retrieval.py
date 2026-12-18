import unittest

from policy_analysis.clause_references import extract_clause_fragments
from policy_analysis.models import Policy, PolicyPage
from policy_analysis.retrieval import select_policy_clauses


def policy_with_pages(*texts):
    document_id = "a" * 64
    pages = tuple(PolicyPage(number, text) for number, text in enumerate(texts, 1))
    return Policy(document_id, "policy.pdf", pages, extract_clause_fragments(pages, document_id))


class PolicyRetrievalTests(unittest.TestCase):
    def test_hail_coverage_and_general_exclusion_have_separate_sources(self):
        policy = policy_with_pages(
            "2.1. Покрывается ущерб от града.",
            "5.1. Не возмещаются повреждения, возникшие во время соревнований.",
        )
        coverage, exclusion = select_policy_clauses(policy, "hail")
        self.assertEqual(coverage["kind"], "coverage")
        self.assertEqual(exclusion["kind"], "exclusion")
        self.assertEqual(exclusion["source"]["page"], 2)
        self.assertEqual(exclusion["source"]["clause_number"], "5.1")
        self.assertIn(exclusion["quote"], policy.pages[1].text)

    def test_separate_deductible_is_sent_with_its_source(self):
        policy = policy_with_pages(
            "2.1. Покрывается ущерб от града.",
            "4.1. Общая франшиза составляет 15 000 руб.",
        )
        coverage, = select_policy_clauses(policy, "hail")
        self.assertEqual(coverage["deductible_rub"], 15_000)
        evidence, = coverage["supporting_quotes"]
        self.assertEqual(evidence["quote"], policy.pages[1].text)
        self.assertEqual(evidence["source"]["page"], 2)
        self.assertEqual(evidence["source"]["clause_number"], "4.1")

    def test_explicit_deductible_overrides_general_amount(self):
        policy = policy_with_pages(
            "2.1. Покрывается ущерб от града. Франшиза 10 000 руб.\n"
            "4.1. Общая франшиза составляет 15 000 руб."
        )
        coverage, = select_policy_clauses(policy, "hail")
        self.assertEqual(coverage["deductible_rub"], 10_000)
        self.assertEqual(coverage["supporting_quotes"], [])

    def test_mixed_clause_keeps_only_the_selected_rule_and_its_context(self):
        policy = policy_with_pages(
            "2. Покрывается ущерб от града. Требуется акт осмотра. "
            "Франшиза 15 000 руб. Естественный износ не покрывается."
        )
        coverage, = select_policy_clauses(policy, "hail")
        self.assertEqual((coverage["kind"], coverage["quote"]),
                         ("coverage", "Покрывается ущерб от града."))
        self.assertEqual(coverage["deductible_rub"], 15_000)
        self.assertEqual([item["quote"] for item in coverage["supporting_quotes"]],
                         ["Требуется акт осмотра.", "Франшиза 15 000 руб."])
        exclusion, = select_policy_clauses(policy, "wear")
        self.assertEqual((exclusion["kind"], exclusion["quote"]),
                         ("exclusion", "Естественный износ не покрывается."))

    def test_rgs_theft_keeps_the_definition_for_both_extracted_layouts(self):
        for separator in (" ", "\n"):
            with self.subTest(separator=repr(separator)):
                policy = policy_with_pages(
                    f"Покрытие и премия{separator}Ущерб и хищение: 1 200 000 руб.\n"
                    "2. Ущерб, хищение и исключения\n"
                    "Ущерб покрывается при ДТП. Хищением признаётся утрата вследствие угона. "
                    "Износ не покрывается."
                )
                coverage, = select_policy_clauses(policy, "theft")
                self.assertEqual((coverage["kind"], coverage["quote"]),
                                 ("coverage", "Хищением признаётся утрата вследствие угона."))
                self.assertEqual(coverage["source"]["clause_number"], "2")
                evidence, = coverage["supporting_quotes"]
                self.assertIn(evidence["quote"], policy.pages[0].text)
