import unittest

from policy_analysis.agent.kasko_facts import scope_evidence
from policy_analysis.retrieval import user_statements


HAIL = "Град повредил капот."
NO_CRASH = "ДТП не было."
NO_EXTRAS = "Дополнительных опций нет."
FULL = f"{HAIL} {NO_CRASH} {NO_EXTRAS}"


class KaskoFactsTests(unittest.TestCase):
    def test_payout_questions_and_site_descriptions_are_not_proof(self):
        examples = (
            ("hail", "Град помял дверь. Положена ли компенсация за ремонт? ДТП не было. Расширений нет."),
            ("theft", "У торгового центра угнали автомобиль. Можно ли рассчитывать на выплату по КАСКО? "
                      "Дополнительных опций нет. Без ДТП."),
            ("vandalism", "Кто-то поцарапал дверь у вокзала. Как получить страховое возмещение? "
                          "Полиция зафиксировала умышленное повреждение. ДТП не было. Расширений нет."),
        )
        for event, facts in examples:
            with self.subTest(facts=facts):
                self.assertEqual(scope_evidence(event, facts), facts)
        for phrase in ("Положена ли компенсация за ДТП?", "Без ДТП? А дополнительные опции есть?",
                       "Можно ли получить выплату, если я врезался в столб?", "На месте ДТП."):
            self.assertIsNone(scope_evidence("hail", FULL + " " + phrase))

    def test_explicit_independent_and_shared_negations(self):
        examples = (
            ("hail", FULL),
            ("hail", "Крышу помяло градом. Без столкновения, без дополнительного покрытия."),
            ("theft", "Автомобиль угнали. Столкновения не было. Нет дополнительных опций."),
            ("theft", "У меня угнали машину. Не было ДТП. Дополнительное покрытие не подключал."),
            ("theft", "Полиция зарегистрировала угон. ДТП и дополнительных опций не было."),
            ("vandalism", "Полиция подтвердила умышленное повреждение машины. ДТП и допопции не было."),
            ("vandalism", "Умышленное повреждение автомобиля зафиксировано полицией. "
                          "ДТП не было. Дополнительного покрытия нет."),
            ("vandalism", "Полиция установила факт умышленного повреждения ТС. "
                          "Столкновения не было. Дополнительные опции не выбраны."),
        )
        for event, facts in examples:
            with self.subTest(facts=facts):
                self.assertEqual(scope_evidence(event, facts), facts)

    def test_quotes_user_words_across_turns_without_agent_questions(self):
        facts = (HAIL + " Ремонт оплатят?\n\nУточнение. Вопрос: Было ДТП?\nОтвет пользователя: "
                 + NO_CRASH + "\n\nУточнение. Вопрос: Что подключено?\nОтвет пользователя: " + NO_EXTRAS)
        quote = scope_evidence("hail", facts)
        self.assertIn(quote, user_statements(facts))
        for phrase in (HAIL, NO_CRASH, NO_EXTRAS):
            self.assertIn(phrase, quote)
        self.assertNotIn("Вопрос", quote)

    def test_agent_prompt_cannot_supply_missing_grounds(self):
        for missing in (HAIL, NO_CRASH, NO_EXTRAS):
            facts = FULL.replace(missing, "") + f"\n\nУточнение. Вопрос: {missing}\nОтвет пользователя: Да."
            self.assertIsNone(scope_evidence("hail", facts))

    def test_no_inference_from_missing_or_incomplete_statement(self):
        for text in (HAIL, NO_CRASH, NO_EXTRAS, f"{HAIL} {NO_CRASH}", f"{HAIL} {NO_EXTRAS}",
                     f"{NO_CRASH} {NO_EXTRAS}", f"{HAIL} {NO_CRASH} Дополнительных опций нет в приложении.",
                     f"{HAIL} {NO_CRASH} Дополнительное покрытие не проверял."):
            self.assertIsNone(scope_evidence("hail", text))
        for event in ("fire", "accident", "theft", "vandalism", "parking", "unknown_party"):
            self.assertIsNone(scope_evidence(event, FULL))

    def test_questions_negation_and_uncertainty_are_not_proof(self):
        for prefix in ("Возможно, ", "Если ", "Предположим, ", "Не уверен, что ", "Может быть, ",
                       "Мне приснилось, что ", "Неверно, что ", "Для примера. ", "Вряд ли "):
            self.assertIsNone(scope_evidence("hail", prefix + FULL))
        for phrase in ("Град не повредил капот.", "Град повредил капот?", "Град или камень?", "Града не было.",
                       "Град мог помять крышу.", "В полисе указан град."):
            self.assertIsNone(scope_evidence("hail", f"{phrase} {NO_CRASH} {NO_EXTRAS}"))
        for fact in (NO_EXTRAS, NO_CRASH):
            self.assertIsNone(scope_evidence("hail", FULL.replace(fact, fact[:-1] + "?")))

    def test_registered_complaint_is_not_a_police_finding(self):
        for phrase in ("Кто-то поцарапал дверь.", "Полиция не подтвердила умышленное повреждение.",
                       "Подал заявление об умышленном повреждении.", "Полиция зафиксировала повреждение.",
                       "Полиция зафиксировала ДТП. Умышленное повреждение предполагаю."):
            self.assertIsNone(scope_evidence("vandalism", f"{phrase} {NO_CRASH} {NO_EXTRAS}"))
        for phrase in ("Машина исчезла.", "Попытка угона.", "Украли сумку.", "Угон не подтвердили.",
                       "Полиция зарегистрировала кражу.", "Полиция установила факт хищения."):
            self.assertIsNone(scope_evidence("theft", f"{phrase} {NO_CRASH} {NO_EXTRAS}"))

    def test_late_updates_and_second_event_block_all_earlier_matches(self):
        for update in ("Ещё был пожар.", "Потом машину угнали.", "Но было столкновение.",
                       "Машина врезалась в столб.", "Сначала было ДТП.", "Покрытие расширено.",
                       "Но опцию купил.", "Ошибся, града не было.", "Дополнительная опция есть.", "Не уверен.",
                       "Град помял другую машину.", "Поправка. ДТП не было."):
            with self.subTest(update=update):
                self.assertIsNone(scope_evidence("hail", FULL + " " + update))
                self.assertIsNone(scope_evidence("hail", FULL + "\n\nУточнение. Вопрос: Что ещё?\n"
                                                 "Ответ пользователя: " + update))
