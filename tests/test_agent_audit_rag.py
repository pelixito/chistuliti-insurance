"""Проверка передачи источников в карточку без сети и вызова GigaChat."""

import unittest
from unittest.mock import patch

from policy_analysis.profile import is_rules_document, profile
from test_agent_audit import Recorder
from test_retrieval import policy_with_pages


class AuditSearchTests(unittest.TestCase):
    def setUp(self):
        search = patch("policy_analysis.profile.ranked_rule_fragments", return_value={})
        self.search = search.start()
        self.addCleanup(search.stop)

    def test_rules_title_across_lines_does_not_create_individual_coverage(self):
        title = "ПРАВИЛА  \nКОМПЛЕКСНОГО СТРАХОВАНИЯ  \nТРАНСПОРТНЫХ СРЕДСТВ"
        document = policy_with_pages("   ", title + "\n(редакция 11.23)",
                                     *(f"{i}. Применяются правила страхования." for i in range(1, 41)))
        self.assertTrue(is_rules_document(document))
        model = Recorder()
        card = profile(document, None, model)
        self.assertEqual(model.requests, [])
        self.assertEqual(card["status"], "ok")
        self.assertEqual(card["fields"], [])
        self.assertIn("правил", card["rules_notice"].lower())
        hint, = card["risks"]
        self.assertIn("полис", hint["value"])
        self.assertIn("программ", hint["value"])
        citation, = hint["citations"]
        self.assertEqual(citation["quote"], title)
        self.assertEqual(citation["source"]["page"], 2)

    def test_policy_mentions_or_contract_sentence_are_not_rules_titles(self):
        for text in ("Полис КАСКО\nПРАВИЛА СТРАХОВАНИЯ ТС",
                     "Правила страхования являются неотъемлемой частью договора.",
                     "Правила страхования\nявляются неотъемлемой частью полиса.",
                     "Правила страхования транспортных средств применяются к настоящему полису.",
                     "Договор страхования. Применяются правила страхования.",
                     "Правила дорожного движения"):
            self.assertFalse(is_rules_document(policy_with_pages(text)), text)
        self.assertTrue(is_rules_document(policy_with_pages(
            "ПРАВИЛА СТРАХОВАНИЯ СРЕДСТВ АВТОТРАНСПОРТА (КАСКО)     2\n1. Общие положения")))

    def test_program_is_checked_even_if_later_pages_are_outside_selected_passages(self):
        pages = [f"{i}. Страховая сумма, объект страхования, страховая премия, франшиза."
                 for i in range(1, 39)]
        rules = policy_with_pages(*pages, "39. Страховые риски определяются выбранной программой.")
        card = profile(policy_with_pages("Полис КАСКО."), rules, Recorder())
        hint, = card["risks"]
        self.assertEqual(hint["citations"][0]["source"]["page"], 39)
        chosen = policy_with_pages(*pages, "39. Программа страхования: «Полное КАСКО».")
        self.assertFalse(profile(chosen, rules, Recorder())["risks"])

    def test_only_bound_rule_fragment_is_used_and_keeps_source(self):
        policy = policy_with_pages("1. КАСКО.")
        quote = "При угоне требуется передать оба комплекта ключей."
        rules = policy_with_pages("1. Введение.", "8. " + quote)
        other = policy_with_pages("9. Угон не покрывается.")
        self.search.return_value = {1: rules.clause_fragments[1], 0: other.clause_fragments[0]}
        risk = {"label": "Обязанности", "value": quote, "citations": [{"index": 1, "quote": quote}]}
        model = Recorder({"risks": [risk]})
        with patch("policy_analysis.profile._ranked_fragments", side_effect=[{}, {}]):
            result = profile(policy, rules, model)
        self.assertTrue(self.search.called)
        for call in self.search.call_args_list:
            self.assertIs(call.args[0], rules)
        texts = [p["text"] for p in model.requests[0]["passages"]]
        self.assertEqual(texts, [policy.pages[0].text, rules.pages[1].text])
        citation, = result["risks"][0]["citations"]
        self.assertEqual(citation["quote"], quote)
        self.assertEqual(citation["source"]["document_kind"], "rules")
        self.assertEqual(citation["source"]["page"], 2)
        self.assertEqual(citation["source"]["clause_number"], "8")

    def test_reviewer_sees_retrieved_exception_even_for_policy_only_draft(self):
        quote = "Защита при угоне."
        policy = policy_with_pages("1. " + quote)
        rules = policy_with_pages("5. Если ключ оставлен в машине, защита не действует.")
        self.search.return_value = {0: rules.clause_fragments[0]}
        field = {"label": "Покрытие", "value": quote, "citations": [{"index": 0, "quote": quote}]}
        model = Recorder({"fields": [field]}, approved=False)
        result = profile(policy, rules, model)
        self.assertEqual(result["status"], "insufficient_evidence")
        self.assertIn(rules.pages[0].text, [p["text"] for p in model.requests[1]["evidence"]])

    def test_unlinked_rules_prompt_references_policy_without_search_or_denial(self):
        policy = policy_with_pages("1. КАСКО.", "6. Применяются Правила страхования редакции 3.")
        card = profile(policy, None, Recorder())
        self.search.assert_not_called()
        self.assertEqual(card["status"], "ok")
        hint, = card["risks"]
        self.assertEqual(hint["label"], "Что уточнить")
        self.assertIn("правил", hint["value"])
        self.assertNotIn("отказ", hint["value"])
        self.assertEqual(hint["citations"][0]["quote"], policy.pages[1].text)
        rules = policy_with_pages("1. Порядок заключения договора.")
        self.assertFalse(profile(policy, rules, Recorder())["risks"])

    def test_program_dependency_is_not_an_exclusion_or_a_selected_option(self):
        rules = policy_with_pages("2. Перечень рисков зависит от выбранной программы страхования.")
        policy = policy_with_pages("1. Полис КАСКО.")
        card = profile(policy, rules, Recorder())
        self.assertEqual(card["fields"], [])
        hint, = card["risks"]
        self.assertEqual(hint["label"], "Что уточнить")
        self.assertIn("программ", hint["value"])
        self.assertEqual(hint["citations"][0]["source"]["document_kind"], "rules")
        selected = policy_with_pages("1. Выбранная программа страхования — «Полное КАСКО».")
        self.assertFalse(profile(selected, rules, Recorder())["risks"])

    def test_appendix_prompt_is_limited_to_coverage_and_can_be_rejected(self):
        policy = policy_with_pages("4. Застрахованные риски указаны в Приложении № 2 к договору.")
        hint, = profile(policy, None, Recorder())["risks"]
        self.assertIn("приложен", hint["value"])
        self.assertEqual(hint["citations"][0]["source"]["clause_number"], "4")
        self.assertFalse(profile(policy, None, Recorder(approved=False))["risks"])
        for text in ("Программа лояльности страховщика.", "Согласие на обработку данных в приложении.",
                     "К этому договору не применяются правила страхования КАСКО.",
                     "Застрахованные риски не зависят от выбранной программы."):
            self.assertFalse(profile(policy_with_pages(text), None, Recorder())["risks"])
