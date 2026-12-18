import unittest
from unittest.mock import patch

from policy_analysis.analysis import REQUEST_INSTRUCTIONS, analyze
from policy_analysis.agent.verdict_agent import EVENT_QUESTIONS
from policy_analysis.retrieval import event_is_stated
from test_policy_analysis import Model
from test_retrieval import policy_with_pages


CASES = {
    "accident": ("Я попал в аварию", "ДТП"),
    "fallen_tree": ("На машину упало дерево", "падение дерева"),
    "parking": ("На парковке помяли дверь", "повреждение на стоянке"),
    "vandalism": ("Вандалы поцарапали кузов", "противоправные действия третьих лиц"),
    "fire": ("Машина загорелась", "пожар"),
    "flood": ("Машину затопило", "наводнение"),
    "glass": ("Треснуло лобовое стекло", "повреждение стёкол"),
    "animal": ("Я столкнулся с лосем", "наезд на животное"),
    "unknown_party": ("Кто-то помял капот", "повреждение неизвестными лицами"),
}


class IncidentTests(unittest.TestCase):
    def test_classification_retrieval_and_clarification(self):
        for event, (facts, risk) in CASES.items():
            with self.subTest(event=event):
                self.assertIn(event, REQUEST_INSTRUCTIONS)
                policy = policy_with_pages(f"2.1. Покрывается {risk}.")
                with patch("policy_analysis.analysis.read_uploaded_policy", return_value=policy):
                    answer = analyze({"facts": facts}, lambda: Model(["confirmed"], event))
                    self.assertEqual(answer["verdict"]["outcome"], "payout")
                    self.assertIn(risk, answer["verdict"]["citations"][0]["quote"])
                    pending = analyze({"facts": facts}, lambda: Model(["unknown"], event))
                    self.assertEqual(pending["question"], EVENT_QUESTIONS[event])
                    followup = {"question": pending["question"], "answer": "Не знаю."}
                    result = analyze({"facts": facts, "event_id": event, "clarifications": [followup]},
                                     lambda: Model(["unknown"], event))
                    self.assertIsNone(result["verdict"])
                    self.assertFalse(result.get("question"))

    def test_specific_exclusion_survives_main_event_selection(self):
        policy = policy_with_pages("1. Покрывается падение дерева.\n2. Повреждение стекла не покрывается.")
        with patch("policy_analysis.analysis.read_uploaded_policy", return_value=policy):
            result = analyze({"facts": "Упало дерево и разбило стекло."},
                             lambda: Model(["confirmed", "confirmed"], "fallen_tree"))
        self.assertEqual(result["verdict"]["outcome"], "denied")
        self.assertEqual(result["verdict"]["source"]["clause_number"], "2")

    def test_question_cannot_confirm_an_incident(self):
        self.assertFalse(event_is_stated("fire", "Пожарная сигнализация"))
        self.assertFalse(event_is_stated("accident", "Без ДТП"))
        self.assertFalse(event_is_stated(
            "fire", "Случай.\n\nУточнение. Вопрос: Был пожар?\nОтвет пользователя: Нет.",
        ))
