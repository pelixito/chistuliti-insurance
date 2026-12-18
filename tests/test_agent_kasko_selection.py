"""Два согласованных перечня вместо вывода об отсутствии риска по умолчанию."""

import unittest
from dataclasses import replace

from policy_analysis.agent.gap_candidates import default_range_gap
from policy_analysis.agent.kasko_selection import closed_selection
from test_agent_gap_candidates import RULES, SELECTION
from test_retrieval import policy_with_pages


TITLE = "Ключевой информационный документ"
SUMMARY = ("Раздел I. ЧТО ЗАСТРАХОВАНО?\n«Повреждение» – повреждение транспортного средства "
           "в результате событий, указанных в п.п.6.1.1 Правил.")
END = "Раздел II. ЧТО НЕ ЗАСТРАХОВАНО?"


class KaskoSelectionTests(unittest.TestCase):
    def setUp(self):
        self.pages = ("1. Полис КАСКО.", SELECTION, TITLE, SUMMARY, END)
        self.policy = policy_with_pages(*self.pages)
        self.quote = default_range_gap(self.policy, policy_with_pages(*RULES))["citations"][0]

    def test_exact_choice_and_whole_summary_are_cited(self):
        first, second = closed_selection(self.policy, self.quote)
        self.assertEqual([first["quote"], second["quote"]], [SELECTION, SUMMARY])
        self.assertEqual([row["source"]["page"] for row in (first, second)], [2, 4])
        self.assertEqual(first["source"]["clause_number"], "4")
        for row in (first, second):
            self.assertEqual(row["role"], "basis")
            self.assertEqual(row["source"]["document_kind"], "policy")

    def test_missing_or_different_summary_never_closes_selection(self):
        for suffix in ((), (SUMMARY, END), (TITLE, SUMMARY), (TITLE, SUMMARY, SUMMARY, END),
                       (TITLE, SUMMARY.replace("6.1.1", "6.1.10"), END),
                       (TITLE, SUMMARY.replace("Повреждение", "Утрата"), END),
                       (TITLE, SUMMARY, "Также покрывается пожар.", END),
                       (TITLE, SUMMARY + " «Утрата» – угон.", END)):
            with self.subTest(suffix=suffix):
                self.assertFalse(closed_selection(policy_with_pages(*self.pages[:2], *suffix), self.quote))

    def test_conflict_elsewhere_or_in_a_continuation_blocks_selection(self):
        for conflict in ("Дополнительно застрахована кража.", "5. Покрывается также затопление.",
                         "Угон включён.", "Настоящий договор распространяется на пожар.",
                         "Страховые риски — «Иные».", "Опция «Стекло» подключена.", "6. См. п.6.1.3 Правил."):
            with self.subTest(conflict=conflict):
                for pages in ((*self.pages, conflict), (self.pages[0], SELECTION + " " + conflict, *self.pages[2:])):
                    self.assertFalse(closed_selection(policy_with_pages(*pages), self.quote))

    def test_no_trust_in_changed_quote_source_or_incomplete_document(self):
        for source in ({"page": 1}, {"clause_number": "9"}, {"document_kind": "rules"},
                       {"document_id": "b" * 64}, {"source_file": "fake.pdf"}):
            quote = {**self.quote, "source": {**self.quote["source"], **source}}
            self.assertFalse(closed_selection(self.policy, quote))
        for quote in (None, {}, {**self.quote, "quote": self.quote["quote"][:-1]}):
            self.assertFalse(closed_selection(self.policy, quote))
        pages = self.policy.pages
        self.assertFalse(closed_selection(replace(self.policy, pages=pages[1:]), self.quote))
        self.assertFalse(closed_selection(replace(self.policy, clause_fragments=self.policy.clause_fragments[1:]),
                                          self.quote))

    def test_another_risk_in_a_later_part_of_the_same_clause_blocks_selection(self):
        body = SELECTION + " Не являются страховыми случаями события, указанные в правилах. " + (
            "Оформление документов обязательно. " * 34
        )
        for suffix in ("Пакет «Защита» включён.", "Застраховано затопление.",
                       "Риск «Наводнение» включен.", "Стороны договорились о дополнительной защите."):
            with self.subTest(suffix=suffix):
                policy = policy_with_pages(self.pages[0], body + suffix, *self.pages[2:])
                self.assertIsNotNone(policy.clause_fragments[1].section_id)
                self.assertFalse(closed_selection(policy, self.quote))
