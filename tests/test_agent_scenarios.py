"""Контроль решений и источников при заданной классификации события."""

import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from policy_analysis.analysis import analyze
from policy_analysis.retrieval import SUPPORTED_EVENTS
from test_policy_analysis import Model
from test_retrieval import policy_with_pages


SCENARIOS = {
    "hail": ("Град повредил кузов.", "ущерб от града"),
    "wear": ("Обнаружен естественный износ двигателя.", "естественный износ"),
    "theft": ("Угнали машину.", "угон автомобиля"),
    "accident": ("Врезался в столб.", "ДТП"),
    "fallen_tree": ("На капот упала ветка.", "падение дерева"),
    "parking": ("На стоянке помяли дверь.", "повреждение на парковке"),
    "vandalism": ("Вандалы разбили зеркало.", "вандализм"),
    "fire": ("Автомобиль сгорел.", "пожар"),
    "flood": ("Автомобиль затопило.", "наводнение"),
    "glass": ("Камень разбил стекло.", "повреждение стекла"),
    "animal": ("Сбил кабана.", "столкновение с животным"),
    "unknown_party": ("Неизвестный водитель повредил кузов.", "ущерб от действий неизвестных лиц"),
}
EXCLUSION = "5.2. Страховщик не выплачивает возмещение за события во время соревнований."


class UnreliableModel(Model):
    """Модель ошибается при оценке фактов или отклоняет собственный вывод."""

    def __init__(self, *, approved=True, evidence=None):
        super().__init__(["confirmed"], "hail")
        self.approved = approved
        self.evidence = evidence

    def invoke(self, messages):
        response = super().invoke(messages)
        answer = json.loads(response.content)
        if "approved" in answer:
            answer["approved"] = self.approved
        if "facts" in answer and self.evidence is not None:
            answer["facts"][0]["evidence"] = self.evidence
        return SimpleNamespace(content=json.dumps(answer, ensure_ascii=False))


def evaluate(facts, policy, model):
    with patch("policy_analysis.analysis.read_uploaded_policy", return_value=policy):
        return analyze({"facts": facts}, lambda: model)


class AgentScenarios(unittest.TestCase):
    def assert_pending(self, answer):
        self.assertEqual(answer["status"], "insufficient_evidence", answer)
        self.assertIsNone(answer["verdict"])

    def test_coverage_and_exception_have_distinct_citations_for_all_categories(self):
        self.assertEqual(set(SCENARIOS), set(SUPPORTED_EVENTS))
        for event, (facts, risk) in SCENARIOS.items():
            policy = policy_with_pages(f"2.1. Покрывается {risk}.", EXCLUSION)
            for status, context, outcome, page, clause in (
                ("refuted", "Это случилось вне соревнований.", "payout", 1, "2.1"),
                ("confirmed", "Это случилось во время соревнований.", "denied", 2, "5.2"),
            ):
                with self.subTest(event=event, outcome=outcome):
                    result = evaluate(f"{facts} {context}", policy, Model(["confirmed", status], event))
                    self.assertEqual(result["status"], "decided", result)
                    verdict = result["verdict"]
                    self.assertEqual(verdict["outcome"], outcome)
                    basis = verdict["citations"][0]
                    self.assertEqual(basis["role"], "basis")
                    self.assertEqual(basis["source"]["page"], page)
                    self.assertEqual(basis["source"]["clause_number"], clause)
                    self.assertIn(basis["quote"], policy.pages[page - 1].text)
                    self.assertIn(risk if page == 1 else "соревнований", basis["quote"])

    def test_unresolved_exclusion_prevents_payout(self):
        for event, (facts, risk) in SCENARIOS.items():
            with self.subTest(event=event):
                policy = policy_with_pages(f"2.1. Покрывается {risk}.", EXCLUSION)
                self.assert_pending(evaluate(facts, policy, Model(["confirmed", "unknown"], event)))

    def test_unrelated_policy_does_not_imply_denial(self):
        policy = policy_with_pages("1. Покрывается угон.")
        self.assert_pending(evaluate("Град помял крыло.", policy, Model(["confirmed"])))

    def test_fact_must_come_from_user_and_pass_review(self):
        policy = policy_with_pages("1. Покрывается ущерб от града.")
        for model in (UnreliableModel(evidence="Кузов повреждён градом."), UnreliableModel(approved=False)):
            with self.subTest(evidence=model.evidence, approved=model.approved):
                self.assert_pending(evaluate("Град помял крыло.", policy, model))

    def test_incident_not_established_despite_confident_model(self):
        for event, facts in (
            ("accident", "ДТП не было."),
            ("fire", "Пожара не было."),
            ("parking", "Машина стоит на парковке."),
            ("theft", "Возможно, машину угнали."),
            ("glass", "Стекло целое."),
        ):
            with self.subTest(event=event, facts=facts):
                policy = policy_with_pages(f"2.1. Покрывается {SCENARIOS[event][1]}.")
                self.assert_pending(evaluate(facts, policy, Model(["confirmed"], event)))
