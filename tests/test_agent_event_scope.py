"""Проверка сопоставления выбранных рисков при вопросе об ином событии."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from policy_analysis.analysis import analyze
from test_agent_gap_candidates import RULES, SELECTION
from test_agent_profile_review import Reviewer
from test_retrieval import policy_with_pages


DAMAGE = "6.1.2. Противоправных действий третьих лиц, за исключением повреждения салона."
THEFT = "6.2. «Хищение, угон» — утрата ТС в результате одного из следующих событий: угона или кражи."
TERMS = (*RULES[:2], DAMAGE, *RULES[3:], THEFT)


class EventScope(unittest.TestCase):
    def ask(self, event="vandalism", facts="Кто-то разбил фару. Полиция зафиксировала умышленное повреждение.",
            choice=SELECTION, rules=TERMS, approved=True, status="insufficient_evidence"):
        policy = policy_with_pages("1. Полис КАСКО.", choice)
        doc = policy_with_pages(*rules)
        model = Reviewer({"decisions": {"R1": approved}}, None)
        with patch("policy_analysis.analysis.read_uploaded_policy", return_value=policy), patch(
            "policy_analysis.analysis.lookup_link", return_value=SimpleNamespace(
                product="kasko", name="Правила", load=lambda: doc)
        ), patch("policy_analysis.analysis.run_agent", return_value={
            "status": status, "message": "Сверьте условия", "question": "Что именно произошло с автомобилем?",
            "verdict": None,
        }):
            return analyze({"facts": facts, "event_id": event}, lambda: model)

    def test_explicit_intent_and_other_event_in_default_range(self):
        reply = self.ask()
        self.assertEqual(reply["status"], "answered")
        self.assertIsNone(reply["verdict"])
        self.assertIn("третьих лиц", reply["message"])
        self.assertNotIn("града", reply["message"])
        self.assertEqual(reply["citations"][-1]["quote"], DAMAGE)

    def test_no_assumption_about_intent_program_or_extra_coverage(self):
        for options in ({"facts": "Вероятно, это умышленное повреждение."},
                        {"facts": "Умышленное повреждение не подтвердилось."},
                        {"facts": "Кто-то задел дверь."}, {"approved": False},
                        {"choice": SELECTION + "\n5. Включено повреждение третьими лицами."},
                        {"rules": TERMS + (DAMAGE,)}, {"rules": TERMS[:2] + TERMS[3:]},
                        {"choice": SELECTION + "\n5. Особые условия. Включены все риски."}):
            with self.subTest(options=options):
                self.assertEqual(self.ask(**options)["status"], "insufficient_evidence")

    def test_separate_theft_risk_only_suggests_checking_an_endorsement(self):
        reply = self.ask("theft", "Зарегистрирован угон.")
        self.assertEqual(reply["status"], "answered")
        self.assertIsNone(reply["verdict"])
        self.assertIn("отдельн", reply["message"].lower())
        self.assertNotIn("исключён", reply["message"])
        self.assertEqual(reply["citations"][-1]["source"]["clause_number"], "6.2")
        wrapped = THEFT.replace("из следующих", "из \nследующих")
        reply = self.ask("theft", "Был угон.", rules=TERMS[:-1] + (wrapped,))
        self.assertEqual(reply["status"], "answered")
        self.assertIn("из \nследующих", reply["citations"][-1]["quote"])
        for options in ({"choice": SELECTION + "\n7. Угон включён."}, {"rules": TERMS[:-1]},
                        {"choice": "4. Страховые риски — «Повреждение»."}, {"approved": False}):
            with self.subTest(options=options):
                self.assertEqual(self.ask("theft", "Был угон.", **options)["status"], "insufficient_evidence")
