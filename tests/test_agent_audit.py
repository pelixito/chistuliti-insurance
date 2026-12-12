"""Проверки карточки КАСКО без обращения к внешней модели."""

import json
import unittest
from types import SimpleNamespace

from policy_analysis.profile import profile
from test_retrieval import policy_with_pages


EXCLUSIONS = (
    "5. Не является страховым случаем событие, если:\n"
    "- в документах ГИБДД отсутствует информация о лицах виновных в совершении ДТП;\n"
    "- установлена обоюдная вина участников ДТП."
)


class Recorder:
    def __init__(self, draft=None, approved=True):
        self.requests = []
        self.draft = draft or {"risks": []}
        self.approved = approved

    def invoke(self, messages):
        self.requests.append(json.loads(messages[-1].content))
        reply = self.draft if len(self.requests) == 1 else {"approved": self.approved}
        return SimpleNamespace(content=json.dumps(reply))


class AgentAuditTests(unittest.TestCase):
    def test_explicit_list_of_two_exclusions_survives_omission_in_draft(self):
        policy = policy_with_pages("1. КАСКО.", EXCLUSIONS)
        model = Recorder()
        result = profile(policy, None, model)
        self.assertEqual(len(result["risks"]), 2)
        self.assertEqual(len(model.requests), 2)
        first, second = result["risks"]
        self.assertIn("ГИБДД", first["value"])
        self.assertIn("обоюдн", second["value"])
        for row in result["risks"]:
            self.assertIn("страховым случаем", row["value"])
            citation, = row["citations"]
            self.assertEqual(citation["quote"], EXCLUSIONS)
            self.assertEqual(citation["source"]["document_kind"], "policy")
            self.assertEqual(citation["source"]["page"], 2)
            self.assertEqual(citation["source"]["clause_number"], "5")

    def test_review_can_reject_automatic_candidates(self):
        model = Recorder(approved=False)
        self.assertFalse(profile(policy_with_pages(EXCLUSIONS), None, model)["risks"])
        self.assertEqual(len(model.requests[-1]["draft"]), 2)

    def test_existing_warning_is_not_duplicated_when_model_paraphrases_it(self):
        risk = {"label": "Исключения", "value": "При обоюдной вине ДТП исключено из покрытия.",
                "citations": [{"index": 0, "quote": EXCLUSIONS}]}
        result = profile(policy_with_pages(EXCLUSIONS), None, Recorder({"risks": [risk]}))
        self.assertEqual([row["value"] for row in result["risks"] if "обоюдн" in row["value"]],
                         [risk["value"]])

    def test_mention_optional_rule_and_qualified_list_are_not_automatic_exclusions(self):
        cover = EXCLUSIONS.replace("Не является", "Является")
        exception = EXCLUSIONS.replace("ДТП;", "ДТП, кроме европротокола;").replace(
            "участников ДТП.", "участников ДТП при перевозке грузов.")
        for text in (cover, exception, "При обоюдной вине уведомить страховщика.",
                     EXCLUSIONS + " Исключение составляют частные поездки."):
            with self.subTest(text=text):
                self.assertFalse(profile(policy_with_pages(text), None, Recorder())["risks"])
        self.assertFalse(profile(policy_with_pages("КАСКО."), policy_with_pages(EXCLUSIONS), Recorder())["risks"])

    def test_long_policy_keeps_separate_fault_conditions(self):
        passages = ["31. ДТП по вине неустановленного лица.",
                    "32. Установлена обоюдная вина участников ДТП."]
        policy = policy_with_pages(
            *(f"{i}. Страховая сумма, объект страхования, страховая премия, франшиза."
              for i in range(1, 31)), *passages)
        model = Recorder()
        profile(policy, None, model)
        selected = [item["text"] for item in model.requests[0]["passages"]]
        for passage in passages:
            self.assertIn(passage, selected)

    def test_review_of_rules_also_sees_individual_terms(self):
        policy = policy_with_pages("1. По данному полису франшиза не применяется.")
        quote = "Франшиза составляет 5000 рублей."
        rules = policy_with_pages("2. " + quote)
        risk = {"label": "Франшиза", "value": quote, "citations": [{"index": 1, "quote": quote}]}
        model = Recorder({"risks": [risk]}, approved=False)
        self.assertFalse(profile(policy, rules, model)["risks"])
        evidence = model.requests[1]["evidence"]
        self.assertEqual({p["kind"] for p in evidence}, {"policy", "rules"})
        self.assertIn(policy.pages[0].text, [p["text"] for p in evidence])
