"""Проверка ссылок черновика по исходным фрагментам, без внешней модели."""

import unittest
from unittest.mock import patch

from policy_analysis.profile import profile
from test_agent_audit import Recorder
from test_retrieval import policy_with_pages


class CardSourceTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("policy_analysis.profile.ranked_rule_fragments", return_value={}))
        self.policy = policy_with_pages("1. Полис КАСКО.", "3. Франшиза 10  000 рублей.")
        self.rules = policy_with_pages("8. Уведомить в течение трёх дней, кроме выходных.")
        self.field = {"label": "Франшиза", "value": "10000 рублей", "source_id": "P1"}
        self.risk = {"label": "Срок уведомления", "value": "Три дня, кроме выходных.", "source_id": "R2"}

    def test_selected_sources_retain_whitespace_page_clause_and_exception(self):
        model = Recorder({"fields": [self.field], "risks": [self.risk]})
        card = profile(self.policy, self.rules, model)
        self.assertEqual(len(model.requests), 2)
        self.assertEqual([p["source_id"] for p in model.requests[0]["passages"]], ["P0", "P1", "R2"])
        self.assertEqual(card["status"], "ok")
        for rows, expected in ((card["fields"], ("policy", 2, "3", self.policy.pages[1].text)),
                               (card["risks"], ("rules", 1, "8", self.rules.pages[0].text))):
            item, = rows
            self.assertEqual(item.keys(), {"label", "value", "citations"})
            citation, = item["citations"]
            source = citation["source"]
            self.assertEqual((source["document_kind"], source["page"], source["clause_number"],
                              citation["quote"]), expected)
        self.assertIn(self.rules.pages[0].text, [p["text"] for p in model.requests[1]["evidence"]])

    def test_empty_legacy_lists_cannot_start_review_or_produce_findings(self):
        empty = {"label": "Вид страхования", "value": "КАСКО", "citations": []}
        model = Recorder({"fields": [empty] * 10, "risks": [{**empty, "label": "Лимиты"}] * 10})
        card = profile(self.policy, self.rules, model)
        self.assertEqual(card["status"], "insufficient_evidence")
        self.assertEqual(len(model.requests), 1)

    def test_identity_source_count_and_numeric_checks_cannot_be_bypassed(self):
        for change in ({"source_id": "P2"}, {"source_id": "P01"}, {"source_id": "P0"},
                       {"source_id": True}, {"source_id": []}, {"source_id": None},
                       {"also_id": "P1"}, {"also_id": "R2"}, {"also_id": None},
                       {"citations": []}, {"value": "20000 рублей"}, {"value": "10000%"}):
            with self.subTest(change=change):
                model = Recorder({"fields": [{**self.field, **change}]})
                self.assertFalse(profile(self.policy, self.rules, model)["fields"])
                self.assertEqual(len(model.requests), 1)
        public = {**self.field, "value": "Три дня", "source_id": "R2"}
        self.assertFalse(profile(self.policy, self.rules, Recorder({"fields": [public]}))["fields"])

    def test_two_sources_still_need_review(self):
        for approved in (True, False):
            model = Recorder({"risks": [{**self.risk, "also_id": "P0"}]}, approved=approved)
            card = profile(self.policy, self.rules, model)
            self.assertEqual(len(model.requests), 2)
            self.assertEqual(len(model.requests[1]["draft"][0]["quotes"]), 2)
            self.assertEqual(bool(card["risks"]), approved)

    def test_sensitive_or_long_fragment_only_exposes_compact_complete_quotes(self):
        quote = "Ремонт до осмотра не допускается, кроме аварийного ремонта."
        text = "1. Полис КАСКО. Телефон +7 900 000 00 01. " + quote + " " + ("Пояснение " * 56).rstrip()
        document = policy_with_pages(text)
        probe = Recorder()
        profile(document, None, probe)
        passage, = probe.requests[0]["passages"]
        self.assertNotIn("source_id", passage)
        parts = passage["source_parts"]
        self.assertNotIn("900", str(parts))
        chosen, = [key for key, prefix in parts.items() if prefix.startswith("Ремонт")]
        risk = {"label": "Осмотр и ремонт", "value": quote, "source_id": chosen}
        model = Recorder({"risks": [risk]})
        card = profile(document, None, model)
        self.assertEqual(card["risks"][0]["citations"][0]["quote"], quote)
        self.assertEqual(model.requests[1]["evidence"][0]["text"], text)
        self.assertNotIn("900", str(card))
        risk["source_id"] = "P0"
        self.assertFalse(profile(document, None, Recorder({"risks": [risk]}))["risks"])

    def test_gap_requires_both_exact_ids_and_preserves_old_guards(self):
        policy = policy_with_pages("1. КАСКО. Опция «Стихия» не выбрана.")
        rules = policy_with_pages("8. Град покрывается только при выборе опции «Стихия».")
        gap = {"policy_id": "P0", "rules_id": "R1",
               "consequence": "Без опции «Стихия» ущерб от града не покрывается.",
               "next_step": "Уточните, можно ли подключить опцию."}
        model = Recorder({"coverage_gaps": [gap]})
        item, = profile(policy, rules, model)["risks"]
        self.assertEqual(item["label"], "Пробел покрытия")
        self.assertEqual([c["quote"] for c in item["citations"]], [policy.pages[0].text, rules.pages[0].text])
        for change in ({"policy_id": "R1"}, {"rules_id": "P0"}, {"rules_id": None}, {"rules_id": "R99"},
                       {"policy": {"index": 0, "quote": "Чужая цитата"}}, {"next_step": "Выплата составит 8%."}):
            with self.subTest(change=change):
                model = Recorder({"coverage_gaps": [{**gap, **change}]})
                self.assertFalse(profile(policy, rules, model)["risks"])
        conditional = policy_with_pages("1. КАСКО. Если опция «Стихия» не выбрана, сообщите нам.")
        self.assertFalse(profile(conditional, rules, Recorder({"coverage_gaps": [gap]}))["risks"])
