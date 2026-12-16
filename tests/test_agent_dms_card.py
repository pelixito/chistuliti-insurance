"""Подтверждённые поля ДМС из индивидуальных записей, без сети."""

import unittest
from unittest.mock import patch

from policy_analysis.profile import profile
from test_agent_audit import Recorder
from test_agent_profile_review import Reviewer
from test_retrieval import policy_with_pages


class MedicalCardTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("policy_analysis.profile.ranked_rule_fragments", return_value={}))
        self.terms = (
            "1. СТРАХОВЩИК \nООО «Маяк», лицензия выдана на неопределённый срок. Телефон +7 900 000 00 01.",
            "3.1. Страховой риск: Добровольное медицинское страхование",
            "3.2. Программа добровольного медицинского страхования (далее Программа ДМС): "
            "Программа добровольного медицинского страхования «Базовая» (приложение №1 к договору).",
            "3.4. Страховая сумма: 100  000 (Сто тысяч) руб. \nСтраховая сумма является агрегатной. "
            "Иные лимиты (посещения и т.п.) определяет программа.",
            "3.5. Территория оказания медицинских услуг (территория страхования): Российская Федерация.",
            "4.1. Общая страховая премия по договору страхования: 5 400 рублей.",
        )

    def test_explicit_terms_reach_draft_and_review_even_among_noisy_fragments(self):
        noisy = tuple(f"{i}. Полис ДМС, страховая сумма, программа ДМС, согласие на обработку данных. "
                      + "Срок действия согласия. " * 22 for i in range(10, 47))
        policy = policy_with_pages("Полис ДМС.", *noisy, *self.terms, "7. Покрытие по п. 9.2 Правил.")
        rules = policy_with_pages("9.2. Нужна запись в клинику.")
        model = Recorder()
        card = profile(policy, rules, model)
        self.assertEqual(len(model.requests), 2)
        for request, key in zip(model.requests, ("passages", "evidence")):
            texts = [p["text"] for p in request[key]]
            self.assertTrue(set(self.terms).issubset(texts))
            self.assertIn(policy.pages[-1].text, texts)
            self.assertIn(rules.pages[0].text, texts)
        fields = {r["label"]: r["value"] for r in card["fields"]}
        self.assertEqual(set(fields), {"Страховщик", "Программа ДМС", "Территория",
                                       "Страховая премия", "Страховая сумма", "Вид страхования"})
        self.assertIn("Базовая", fields["Программа ДМС"])
        self.assertIn("агрегат", fields["Страховая сумма"])
        self.assertIn("100 000", fields["Страховая сумма"])
        self.assertEqual(fields["Страховая премия"], "5 400 рублей")
        self.assertEqual(fields["Территория"], "Российская Федерация")
        self.assertEqual(fields["Страховщик"], "ООО «Маяк»")
        self.assertNotIn("900", str(card))
        self.assertFalse(card["risks"])
        for row in card["fields"]:
            citation, = row["citations"]
            ref = citation["source"]
            self.assertEqual(ref["document_kind"], "policy")
            self.assertIn(citation["quote"], policy.pages[ref["page"] - 1].text)
            self.assertIsNotNone(ref["clause_number"])

    def test_independent_rejection_does_not_restore_model_duplicate(self):
        policy = policy_with_pages("Полис ДМС.", self.terms[3], self.terms[5])
        draft = {"fields": [{"label": "Страховая сумма", "value": "100 000 руб.", "source_id": "P1.1"}]}
        model = Reviewer(draft, {"decisions": {"F1": False, "F2": True}})
        result = profile(policy, None, model)
        self.assertEqual([r["label"] for r in result["fields"]], ["Страховая премия"])
        self.assertEqual(len(model.requests[1]["draft"]), 2)
        self.assertIn("агрегат", model.requests[1]["draft"][0]["value"])
        self.assertFalse(profile(policy, None, Recorder(approved=False))["fields"])

    def test_rules_and_an_ambiguous_or_conditional_policy_cannot_supply_default_values(self):
        policy = policy_with_pages(
            "Полис ДМС.", "2. Программа ДМС: «Первая» или «Вторая».",
            "3. Страховая премия: 300 рублей при выборе пакета.",
            "4. Страховая сумма: 1000 рублей.", "5. Страховая сумма: 1500 рублей.",
            "6. Территория страхования: РФ, кроме отдельных регионов.",
            "7. Договор действует с __________ по __________.",
        )
        self.assertFalse(profile(policy, policy_with_pages(*self.terms), Recorder())["fields"])

    def test_short_program_and_territory_are_kept_without_assuming_selected_services(self):
        policy = policy_with_pages("Полис ДМС.", "2. Программа ДМС: «Семейная».",
                                   "3. Территория страхования: РФ.")
        card = profile(policy, None, Recorder())
        self.assertEqual([r["label"] for r in card["fields"]], ["Территория", "Программа ДМС"])
        self.assertFalse(card["risks"])

    def test_fragment_without_a_whole_id_does_not_confirm_other_fields_or_personal_data(self):
        policy = policy_with_pages("Полис ДМС.", self.terms[0], "2. Программа ДМС: «Контакт buyer@example.test».")
        draft = {"fields": [{"label": "Объект страхования", "value": "Взрослый", "source_id": "P1"}]}
        model = Recorder(draft)
        card = profile(policy, None, model)
        self.assertNotIn("source_id", model.requests[0]["passages"][1])
        self.assertEqual([r["label"] for r in card["fields"]], ["Страховщик"])
        self.assertNotIn("900", str(card))
        self.assertNotIn("buyer@", str(card))

    def test_placeholders_and_conditional_amounts_do_not_create_program_or_sum(self):
        document = policy_with_pages("Полис ДМС.", "2. Программа ДМС: «________».",
                                     "3. Страховая сумма: 100 000 (если опция выбрана) рублей.")
        self.assertFalse(profile(document, None, Recorder())["fields"])

    def test_other_product_never_gets_medical_defaults(self):
        policy = policy_with_pages("Полис КАСКО.", self.terms[3].split("Иные")[0].strip(), self.terms[5])
        self.assertFalse(profile(policy, None, Recorder())["fields"])
