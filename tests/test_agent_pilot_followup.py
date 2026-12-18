import unittest

from policy_analysis.agent.exclusions import extract_exclusions
from policy_analysis.profile import profile
from test_agent_gap_candidates import SELECTION
from test_agent_kasko_scope_verdict import DETAILS
from test_agent_profile_review import Reviewer
from test_retrieval import policy_with_pages


class Followup(unittest.TestCase):
    def test_parenthetical_reference_and_continuation(self):
        policy = policy_with_pages("4.5. Программа ДМС не включает следующие медицинские услуги:\n"
                                   "- массаж (кроме п.1.3. Программы ДМС);",
                                   "- проведение профилактических осмотров;\n- лечение за рубежом.",
                                   "- новая услуга.")
        rows = extract_exclusions(policy)
        self.assertEqual(len(rows), 3)
        self.assertIn("Программы ДМС)", rows[0]["text"])
        self.assertEqual([x["source"]["page"] for x in rows[1]["citations"]], [1, 2])
        self.assertFalse(extract_exclusions(policy_with_pages("1. Не возмещается ремонт (кроме п.1.3.")))

    def test_distinct_qualifications_and_repeated_summary(self):
        policy = policy_with_pages("1. Не является страховым случаем убыток, вызванный:\n- повреждением дисков;",
                                   "2. Не являются страховыми случаями:\nа) убыток, вызванный повреждением дисков;\n"
                                   "б) повреждение стекла при перевозке.")
        rules = policy_with_pages("3. Не являются страховыми случаями:\n- повреждение стекла при перевозке;\n"
                                  "- повреждение стекла при перевозке без упаковки.")
        rows = extract_exclusions(policy, rules)
        self.assertEqual(len(rows), 3)
        self.assertIn("без упаковки", rows[-1]["text"])

    def test_repeated_rules_heading_and_word_wrap(self):
        p = policy_with_pages("1. Не являются страховыми случаями:\nа) поломка стоп- сигнала;\n"
                              "б) дождь и (или) снег.")
        rules = policy_with_pages("5. В соответствии с настоящими Правилами страхования не являются "
                                  "страховыми рисками и страховыми случаями:\n5.1. Поломка стопсигнала.\n"
                                  "5.2. Дождь или снег.")
        self.assertEqual(len(extract_exclusions(p, rules)), 2)

    def test_bullet_amounts_are_not_clause_numbers(self):
        p = policy_with_pages("1. Не возмещаются расходы:\n- 10 000 рублей за осмотр;\n"
                              "- 20 000 рублей за осмотр.")
        self.assertEqual(len(extract_exclusions(p)), 2)

    def test_unrelated_list_does_not_inherit_exclusion(self):
        p = policy_with_pages("1. Не являются страховыми случаями:\n- пожар;",
                              "2. Покрываются риски:\n- угон.")
        self.assertEqual(len(extract_exclusions(p)), 1)

    def test_named_rule_requires_corresponding_risk(self):
        rules = policy_with_pages("3. При страховании по риску «Пожар» не являются страховыми случаями:\n"
                                  "- короткое замыкание.", "4. Не возмещается моральный вред.")
        policy = policy_with_pages("1. Полис КАСКО.", SELECTION, *DETAILS)
        self.assertEqual(len(extract_exclusions(policy, rules)), 1)
        self.assertEqual(len(extract_exclusions(policy_with_pages(SELECTION), rules)), 2)

    def test_notice_deadline_must_be_grounded(self):
        for quote, value, expected in (
                ("Событие должно произойти в пределах территории в период действия полиса.",
                 "Нет чёткого срока уведомления.", False),
                ("Уведомить страховщика в течение суток.", "Срок уведомления не установлен.", False),
                ("Сообщить страховщику о событии незамедлительно.", "Незамедлительно.", True)):
            policy = policy_with_pages("1. Полис КАСКО. " + quote)
            risk = {"label": "Срок уведомления", "value": value, "citations": [{"index": 0, "quote": quote}]}
            card = profile(policy, None, Reviewer({"risks": [risk]}, {"approved": True}))
            self.assertEqual(bool(card["risks"]), expected, quote)

    def test_primary_gap_is_explicit_and_reviewed(self):
        for approved in (True, False):
            p = policy_with_pages("1. Полис КАСКО.", "2. Риск «Пожар» не включён в полис.")
            card = profile(p, None, Reviewer({}, {"decisions": {"R1": approved}}))
            self.assertEqual(bool(card["risks"]), approved)
            if approved:
                self.assertEqual(card["risks"][0]["label"], "Пробел покрытия")
                self.assertIn("Пожар", card["risks"][0]["value"])
        for text in ("2. Риск «Пожар» не включён в полис, кроме летнего периода.",
                     "2. Риск «Пожар» не включён в полис.\n3. Дополнительно включён риск «Пожар»."):
            p = policy_with_pages("1. Полис КАСКО.", text)
            self.assertFalse(profile(p, None, Reviewer({}, {"decisions": {"R1": True}}))["risks"])
