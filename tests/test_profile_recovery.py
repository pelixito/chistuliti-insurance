import json
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from policy_analysis.profile import profile
from test_retrieval import policy_with_pages


class RecoveryTest(unittest.TestCase):
    def setUp(self):
        self.policy = policy_with_pages(*[f"{i}. Страховая сумма 500 рублей." for i in range(1, 21)])

    def test_format_failure_and_rejection_are_distinct(self):
        for reply, count in [('{"fields":', 2), ("Я не могу помочь с этим запросом.", 1),
                             ("Как и любая языковая модель, GigaChat ...", 1)]:
            model = Mock()
            model.invoke.return_value = SimpleNamespace(content=reply)
            result = profile(self.policy, None, model)
            self.assertEqual(result["status"], "error")
            self.assertEqual(model.invoke.call_count, count)
            self.assertFalse(result["risks"])

    def test_shorter_retry_still_requires_approval(self):
        calls = []

        def invoke(messages):
            data = json.loads(messages[-1].content)
            calls.append(data)
            if len(calls) == 1:
                return SimpleNamespace(content='{"fields":')
            if len(calls) == 2:
                return SimpleNamespace(content=json.dumps({"fields": [{"label": "Страховая сумма",
                    "value": "500 рублей", "source_id": data["passages"][0]["source_id"]}]}))
            return SimpleNamespace(content='{"approved": false}')

        result = profile(self.policy, None, SimpleNamespace(invoke=invoke))
        self.assertEqual(len(calls), 3)
        self.assertLess(len(calls[1]["passages"]), len(calls[0]["passages"]))
        self.assertFalse(result["fields"])
