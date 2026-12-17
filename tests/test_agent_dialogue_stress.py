"""Проверка вариантов явных ответов клиента без сети."""

import unittest

from policy_analysis.agent.kasko_facts import scope_evidence


def dialogue(event_text, reply):
    return f"{event_text}\n\nУточнение. Вопрос: Было ДТП или дополнительное покрытие?\nОтвет пользователя: {reply}"


class DialogueStress(unittest.TestCase):
    def test_explicit_combined_answers(self):
        for event, text in (("hail", "Градом помяло крышу."), ("hail", "Капот побило градом."),
                            ("theft", "У меня угнали машину.")):
            for reply in ("ДТП не было и дополнительных опций нет.",
                          "Ни ДТП, ни дополнительных опций не было.",
                          "Не было ни расширений, ни столкновения.",
                          "Расширений нет и аварии не было."):
                with self.subTest(text=text, reply=reply):
                    self.assertEqual(scope_evidence(event, dialogue(text, reply)), text + "\n\n" + reply)

    def test_ambiguous_responses_do_not_close_case(self):
        for reply in ("Нет.", "Не было ни ДТП, ни свидетелей.", "ДТП не было и покрытие есть.",
                      "Ни ДТП, ни дополнительных опций не было?", "ДТП не было и расширений нет, наверное.",
                      "ДТП не было и расширений нет. Позже произошло столкновение."):
            with self.subTest(reply=reply):
                self.assertIsNone(scope_evidence("hail", dialogue("Град помял крышу.", reply)))
