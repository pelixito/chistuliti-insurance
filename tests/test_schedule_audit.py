import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from policy_analysis.analysis import analyze
from policy_analysis.profile import profile
from test_risk_schedule import doc, OPTIONS, TABLE


class AuditTest(unittest.TestCase):
    def setUp(self):
        self.policy = doc((None, "Страховой полис КАСКО"), *TABLE)
        self.rules = doc(*OPTIONS, key="b")

    @patch("policy_analysis.profile.product_scope", return_value=("kasko", None))
    def test_partial_table_is_literal_and_marked(self, scope):
        from dataclasses import replace
        model = SimpleNamespace(invoke=lambda _: SimpleNamespace(content="Ответ модели недоступен."))
        for mode in (False, True):
            card = profile(self.policy, self.rules, model, audit_enabled=mode)
            self.assertTrue(card["partial"])
            self.assertEqual(card["model_status"], "invalid_format")
            self.assertIn("Частичная", card["rules_notice"])
            self.assertEqual(len(card["fields"]), 1)
            self.assertIn("7.3.8", card["fields"][0]["value"])
            self.assertEqual(len(card["risks"]), int(mode))
            if mode:
                self.assertEqual(card["risks"][0]["label"], "Сверка таблицы")
                self.assertIn("Хищение ТС", card["risks"][0]["value"])
        broken = replace(self.rules, pages=())
        self.assertEqual(profile(self.policy, broken, model)["status"], "error")
        self.assertEqual(profile(self.policy, None, model)["status"], "error")

    @patch("policy_analysis.profile.product_scope", return_value=("kasko", None))
    def test_equal_input_and_review(self, scope):
        inputs = []
        for audit, accept in [(False, True), (True, False), (True, True)]:
            def invoke(messages):
                data = json.loads(messages[-1].content)
                if "draft" in data:
                    return SimpleNamespace(content=json.dumps({"approved": accept}))
                inputs.append(data)
                return SimpleNamespace(content='{"fields":[],"risks":[]}')
            card = profile(self.policy, self.rules, SimpleNamespace(invoke=invoke), audit_enabled=audit)
            gaps = [r for r in card["risks"] if r["label"] == "Пробел покрытия"]
            self.assertEqual(len(gaps), int(audit and accept))
            if gaps:
                self.assertIn("Хищение ТС", gaps[0]["value"])
                self.assertEqual({c["source"]["document_kind"] for c in gaps[0]["citations"]}, {"policy", "rules"})
        self.assertEqual(inputs[0], inputs[2])

    def test_cited_message_requires_audit_and_no_extension(self):
        with patch("policy_analysis.analysis.read_uploaded_policy", return_value=self.policy), \
             patch("policy_analysis.analysis.product_scope", return_value=("kasko", None)), \
             patch("policy_analysis.analysis.read_linked_rules", return_value=self.rules), \
             patch("policy_analysis.analysis.rule_reference", return_value=(True, "1.2")), \
             patch("policy_analysis.analysis.classify_request", return_value=("theft", "")):
            for audit, extra in [(True, "Дополнительных опций нет."), (True, "Куплена опция от угона."),
                                 (True, "Дополнительных опций нет. Но купил расширение."),
                                 (False, "Дополнительных опций нет.")]:
                result = analyze({"facts": "Автомобиль похитили. " + extra, "pdf_base64": "..."}, lambda: None,
                                 audit_enabled=audit)
                self.assertIsNone(result.get("verdict"))
                self.assertEqual(result["status"] == "answered", audit and extra == "Дополнительных опций нет.")
                if result["status"] == "answered":
                    self.assertIn("Хищение ТС", result["message"])
                    self.assertIn("7.3.9", [c["source"]["clause_number"] for c in result["citations"]])
