import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import MagicMock

from policy_analysis.agent.gigachat import ChatModel, HumanMessage
from policy_analysis.privacy import Redactor, protected_matches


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

    def test_people_and_companies_in_passages(self):
        passages = [
            'Страхователь: ООО "Север и Юг"',
            'ПАО СК «Север»',
            'Организация: «Север»',
            'ИП Петров Пётр Сергеевич',
            'Водитель: Петров П. С.',
            'П. С. Петров',
            'Пётр Сергеевич Петров',
            'ПЕТРОВ ПЁТР СЕРГЕЕВИЧ',
            'Пётр Петров',
            'Фамилия: Ким\nИмя: Анна',
            'Ф.И.О.: Ким\nАнна\nСергеевна',
        ]
        data = {"passages": [{"text": text, "index": i} for i, text in enumerate(passages)]}
        reply = self.model.invoke([HumanMessage(json.dumps(data, ensure_ascii=False))])
        self.assertEqual(json.loads(reply.content), data)
        masked = json.loads(self.sent[0])
        for item in masked["passages"]:
            self.assertNotRegex(item["text"], r"(?i)север|юг|петр|пётр|серге|ким|анна|П\.|С\.")
            self.assertIn("[", item["text"])

    def test_requisites_and_coverage(self):
        text = ("ООО Север ИНН 1234567890, ОГРН 1234567890123, р/с 12345678901234567890\n"
                "Дата рождения: 15.03.1980, СНИЛС 123-456-789 01, госномер А123ВС196\n"
                "Адрес регистрации: г. Тула, ул. Садовая, д. 2\n")
        coverage = "Водитель ТС обязан сообщить о ДТП. С 01.01.2026 франшиза 15 000 ₽."
        reply = self.model.invoke([HumanMessage(text + coverage)])
        self.assertEqual(reply.content, text + coverage)
        self.assertTrue(self.sent[0].endswith(coverage))
        self.assertNotRegex(self.sent[0], "Север|123456|15.03.1980|123-456|А123|Тула|Садовая")

    def test_json_response_to_plain_contract(self):
        redactor = Redactor()
        text = 'ООО "Север" и Иванов Иван Иванович'
        masked = redactor.mask_message(text)
        self.assertNotIn("Север", masked)
        reply = json.dumps({"quote": masked})
        self.assertEqual(json.loads(redactor.restore_message(reply))["quote"], text)

    def test_local_cli_without_model(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "policy.txt"
            original = "ООО «Север», Иванов Иван Иванович, франшиза 15000 руб."
            path.write_text(original, encoding="utf-8")
            output = subprocess.check_output(
                [sys.executable, "-S", "-m", "policy_analysis.privacy", str(path)],
                encoding="utf-8",
            )
            self.assertNotRegex(output, "Север|Иван")
            self.assertIn("15000 руб.", output)
            self.assertEqual(path.read_text(encoding="utf-8"), original)

    def test_manual_replacements_overlap_and_survive_json_round_trip(self):
        values = dict.fromkeys(["Код [42]", "[42] Секрет", "аба"], "manual")
        redactor = Redactor(protected_matches(values))
        text = "КОД\n[42] секрет, код  [42] Секрет, абаба"
        request = json.dumps({"text": text}, ensure_ascii=False)
        masked = redactor.mask_message(request)
        self.assertNotRegex(masked, r"(?i)код|42\]|секрет|[аб]")
        self.assertEqual(json.loads(redactor.restore_message(masked))["text"], text)
