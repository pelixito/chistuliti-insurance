import json
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock

from policy_analysis.agent.gigachat import ChatModel, HumanMessage


class PrivacyTests(unittest.TestCase):
    def setUp(self):
        self.sent = []
        self.client = MagicMock()
        self.client.__enter__.return_value.chat.side_effect = self.echo
        self.model = ChatModel(lambda: self.client)

    def echo(self, payload):
        content = payload["messages"][0]["content"]
        self.sent.append(content)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))])

    def test_json_round_trip(self):
        values = ["ivan+car@company.ru", "+7 (912) 123-45-67", "89121234567",
                  "45 11 № 234567", "XTA210990Y2765432"]
        quote = f'{values[0]}, {values[1]}, {values[2]}, паспорт РФ {values[3]}, VIN: {values[4]}'
        request = json.dumps({"quote": quote, "repeat": quote}, ensure_ascii=False)
        response = self.model.invoke([HumanMessage(request)])
        self.assertEqual(response.content, request)
        masked = json.loads(self.sent[0])
        self.assertEqual(masked["quote"], masked["repeat"])
        for value in values:
            self.assertNotIn(value, self.sent[0])

    def test_unrelated_numbers(self):
        text = "С 12.12.2026 до 12.12.2027, 89000000000 руб., 8 000 000 ₽, " + "89121234567abcdef" * 4
        self.model.invoke([HumanMessage(text)])
        self.assertEqual(self.sent[0], text)

    def test_no_shared_replacements(self):
        self.model.invoke([HumanMessage("ivan@example.com")])
        self.model.invoke([HumanMessage("ivan@example.com")])
        self.assertNotEqual(*self.sent)
        result = self.model.invoke([HumanMessage(self.sent[0] + " peter@example.com")])
        self.assertEqual(result.content, self.sent[0] + " peter@example.com")
