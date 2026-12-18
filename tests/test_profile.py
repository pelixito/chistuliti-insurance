import json
import unittest
from types import SimpleNamespace

from policy_analysis.profile import profile
from test_retrieval import policy_with_pages


def model_for(draft, approved=True):
    replies = iter([draft, {"approved": approved}])
    return SimpleNamespace(invoke=lambda messages: SimpleNamespace(content=json.dumps(next(replies))))


class ProfileTests(unittest.TestCase):
    def setUp(self):
        self.quote = "Безусловная франшиза 10 000 рублей."
        self.policy = policy_with_pages("1. " + self.quote)
        self.field = {"label": "Франшиза", "value": "10000 рублей",
                      "citations": [{"index": 0, "quote": self.quote}]}

    def test_policy_and_rules(self):
        quote = "Уведомить страховщика в течение 5 дней."
        rules = policy_with_pages("2. " + quote)
        risk = {"label": "Срок уведомления", "value": "5 дней", "citations": [{"index": 1, "quote": quote}]}
        result = profile(self.policy, rules, model_for({"fields": [self.field], "risks": [risk]}))
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["fields"][0]["citations"][0]["source"]["page"], 1)
        self.assertEqual(result["risks"][0]["citations"][0]["source"]["document_kind"], "rules")

    def test_invalid_data_and_rejected_review(self):
        for item in (dict(self.field, value="20000 рублей"), dict(self.field, citations=[]),
                     dict(self.field, citations=[{"index": 0, "quote": "Несуществующая цитата"}])):
            result = profile(self.policy, None, model_for({"fields": [item]}))
            self.assertEqual(result["status"], "insufficient_evidence")
        result = profile(self.policy, None, model_for({"fields": [self.field]}, approved=False))
        self.assertFalse(result["fields"])

    def test_rule_cannot_set_individual_deductible(self):
        policy = policy_with_pages("1. Полис КАСКО.")
        result = profile(policy, self.policy, model_for({"fields": [self.field]}))
        self.assertFalse(result["fields"])

    def test_late_risk_keeps_source_and_review_sees_exception(self):
        quote = "Выплата производится с учётом износа."
        exception = "Исключение составляют новые автомобили."
        policy = policy_with_pages(
            *(f"{i}. Страховая сумма, объект страхования, страховая премия, франшиза."
              for i in range(1, 31)),
            f"31. {quote} {exception}",
        )
        requests = []

        def invoke(messages):
            request = json.loads(messages[-1].content)
            requests.append(request)
            if len(requests) == 2:
                return SimpleNamespace(content='{"approved":true}')
            index = next(p["index"] for p in request["passages"] if quote in p["text"])
            risk = {"label": "Износ и уменьшение выплаты", "value": quote + " " + exception,
                    "citations": [{"index": index, "quote": quote + " " + exception}]}
            return SimpleNamespace(content=json.dumps({"risks": [risk]}))

        result = profile(policy, None, SimpleNamespace(invoke=invoke))
        citation = result["risks"][0]["citations"][0]
        self.assertEqual(citation["source"]["page"], 31)
        self.assertEqual(citation["quote"], quote + " " + exception)
        self.assertEqual(requests[1]["evidence"][0]["text"], policy.pages[-1].text)

    def test_risk_signal_alone_does_not_create_a_finding(self):
        policy = policy_with_pages("1. Просрочка взноса не влияет на выплату.")
        result = profile(policy, None, model_for({"risks": []}))
        self.assertEqual(result["risks"], [])

    def test_review_can_reject_quote_cut_before_exception(self):
        quote = "Ремонт до осмотра запрещён"
        policy = policy_with_pages(f"1. {quote}, кроме аварийного ремонта.")
        risk = {"label": "Осмотр и ремонт", "value": quote,
                "citations": [{"index": 0, "quote": quote}]}

        def invoke(messages):
            request = json.loads(messages[-1].content)
            if "evidence" in request:
                self.assertIn("кроме аварийного ремонта", request["evidence"][0]["text"])
                return SimpleNamespace(content='{"approved":false}')
            return SimpleNamespace(content=json.dumps({"risks": [risk]}))

        result = profile(policy, None, SimpleNamespace(invoke=invoke))
        self.assertFalse(result["risks"])
