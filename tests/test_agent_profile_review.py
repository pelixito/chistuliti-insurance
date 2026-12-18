"""Выборочное подтверждение строк карточки на вымышленных условиях, без сети."""

import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from policy_analysis.agent.review import verify_model_answer
from policy_analysis.profile import profile
from test_retrieval import policy_with_pages


class Reviewer:
    def __init__(self, draft, review):
        self.requests = []
        self.responses = iter((draft, review))

    def invoke(self, messages):
        self.requests.append(json.loads(messages[-1].content))
        value = next(self.responses)
        return SimpleNamespace(content=value if isinstance(value, str) else json.dumps(value))


def row(label, value, quote, index=0):
    return {"label": label, "value": value, "citations": [{"index": index, "quote": quote}]}


class ProfileReviewTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("policy_analysis.profile.ranked_rule_fragments", return_value={}))
        self.fee = "Безусловная франшиза 10 000 рублей."
        option = "Опция «Стихия» не выбрана."
        condition = "Град покрывается только при выборе опции «Стихия»."
        self.policy = policy_with_pages(f"1. Полис КАСКО. {self.fee} {option}")
        self.rules = policy_with_pages("8. " + condition)
        self.field = row("Вид страхования", "КАСКО", "Полис КАСКО.")
        self.risk = row("Франшиза", self.fee, self.fee)
        self.gap = {
            "consequence": "Без опции «Стихия» град не входит в покрытие.",
            "next_step": "Уточните, можно ли подключить эту опцию.",
            "policy": {"index": 0, "quote": option},
            "rules": {"index": 1, "quote": condition},
        }

    def test_partial_review_uses_final_row_ids_and_preserves_original_quotes(self):
        wrong = row("Страховщик", "Другой", "Несуществующая цитата")
        disputed = row("Франшиза", "Условная, 10000 рублей", self.fee)
        draft = {"fields": [wrong, disputed, self.field], "risks": [self.risk],
                 "coverage_gaps": [self.gap, self.gap]}
        model = Reviewer(draft, {"decisions": {"R2": True, "F2": False, "R1": False, "F1": True}})
        card = profile(self.policy, self.rules, model)
        self.assertEqual(len(model.requests), 2)
        self.assertEqual(card["status"], "ok")
        self.assertEqual([(r["id"], r["label"]) for r in model.requests[1]["draft"]], [
            ("F1", "Вид страхования"), ("F2", "Франшиза"), ("R1", "Пробел покрытия"), ("R2", "Франшиза"),
        ])
        self.assertEqual([r["value"] for r in card["fields"]], ["КАСКО"])
        risk, = card["risks"]
        self.assertEqual(risk.keys(), {"label", "value", "citations"})
        self.assertEqual(risk["value"], self.fee)
        self.assertEqual(risk["citations"][0]["quote"], self.fee)
        self.assertEqual(risk["citations"][0]["source"]["clause_number"], "1")

    def test_gap_can_survive_a_disputed_field_with_both_sources(self):
        draft = {"fields": [self.field], "coverage_gaps": [self.gap]}
        model = Reviewer(draft, {"decisions": {"F1": False, "R1": True}})
        card = profile(self.policy, self.rules, model)
        self.assertEqual(card["fields"], [])
        gap, = card["risks"]
        self.assertEqual(gap["label"], "Пробел покрытия")
        self.assertIn(self.gap["next_step"], gap["value"])
        self.assertEqual([(c["source"]["document_kind"], c["source"]["clause_number"])
                          for c in gap["citations"]], [("policy", "1"), ("rules", "8")])
        quotes = model.requests[1]["draft"][1]["quotes"]
        self.assertEqual([(q["kind"], q["clause_number"]) for q in quotes], [("policy", "1"), ("rules", "8")])

    def test_full_exception_can_disqualify_one_dms_row_while_preserving_a_limit(self):
        policy = policy_with_pages("1. Полис ДМС. Лимит три визита.")
        quote = "Нужно согласование"
        rules = policy_with_pages("6. " + quote + ", кроме первого визита.")
        risks = [row("Согласование услуг", quote, quote, 1), row("Лимиты", "Три визита", "Лимит три визита.")]
        model = Reviewer({"risks": risks}, {"decisions": {"R1": True, "R2": False}})
        card = profile(policy, rules, model)
        self.assertIn(rules.pages[0].text, [p["text"] for p in model.requests[1]["evidence"]])
        self.assertEqual([r["label"] for r in card["risks"]], ["Лимиты"])

    def test_generated_hint_also_needs_its_own_approval(self):
        policy = policy_with_pages("1. Полис КАСКО. Застрахованные риски указаны в Приложении № 2 к договору.")
        model = Reviewer({"fields": [self.field]}, {"decisions": {"F1": False, "R1": True}})
        card = profile(policy, None, model)
        self.assertFalse(card["fields"])
        self.assertEqual([r["label"] for r in card["risks"]], ["Что уточнить"])

    def test_invalid_or_negative_review_never_leaves_an_unchecked_row(self):
        for reply in (
            {"decisions": {"F1": False, "R1": False}}, {"decisions": {"F1": True}},
            {"decisions": {"F1": True, "R2": True}}, {"decisions": {"F1": True, "R1": 1}},
            {"decisions": {"F1": "true", "R1": True}}, {"decisions": [True, False]},
            {"decisions": {"F1": True, "R1": True}, "approved": True},
            '{"decisions":{"F1":false,"F1":true,"R1":true}}',
            '{"approved":false,"approved":true}', {"approved": 1}, {"approved": False},
            {"approved": True, "value": "Другой лимит"}, "{}", "null", '{"decisions":',
        ):
            with self.subTest(reply=reply):
                model = Reviewer({"fields": [self.field], "risks": [self.risk]}, reply)
                card = profile(self.policy, None, model)
                self.assertEqual(len(model.requests), 2)
                self.assertEqual(card["status"], "insufficient_evidence")
                self.assertEqual(card["fields"] + card["risks"], [])

    def test_legacy_approval_still_works_and_new_schema_is_only_for_cards(self):
        model = Reviewer({"fields": [self.field], "risks": [self.risk]}, {"approved": True})
        card = profile(self.policy, None, model)
        self.assertEqual(len(card["fields"] + card["risks"]), 2)
        other = Reviewer({"decisions": {"F1": True}}, None)
        self.assertFalse(verify_model_answer(other, "Вопрос", "Ответ"))

    def test_unrelated_or_waived_option_cannot_establish_a_gap(self):
        for text in ("Град входит в базовое покрытие.", "Град покрывается без опции «Стихия»."):
            with self.subTest(rule=text):
                gap = {**self.gap, "rules": {"index": 1, "quote": text}}
                model = Reviewer({"coverage_gaps": [gap], "risks": [self.risk]}, {"approved": True})
                card = profile(self.policy, policy_with_pages("8. " + text), model)
                self.assertEqual([r["label"] for r in card["risks"]], ["Франшиза"])

    def test_matching_limit_is_a_risk_only_even_when_clause_numbers_differ(self):
        limit = "Лимит три визита за год."
        policy = policy_with_pages("1. Полис ДМС.", "2. " + limit)
        rules = policy_with_pages("8. " + limit)
        gap = {"policy": {"index": 1, "quote": "2. " + limit}, "rules": {"index": 2, "quote": "8. " + limit},
               "consequence": "После трёх визитов защита ограничена.", "next_step": "Уточните лимит."}
        risk = row("Лимиты", limit, limit, 1)
        model = Reviewer({"risks": [risk], "coverage_gaps": [gap]}, {"approved": True})
        self.assertEqual([r["label"] for r in profile(policy, rules, model)["risks"]], ["Лимиты"])

    def test_unsupported_percent_and_promised_outcome_do_not_survive_global_approval(self):
        quote = "Лимит 8 визитов в год."
        policy = policy_with_pages("1. ДМС. " + quote)
        risks = [row("Лимиты", value, quote) for value in (quote, "Лимит 8%.", "Выплата гарантирована.")]
        model = Reviewer({"risks": risks}, {"approved": True})
        self.assertEqual([r["value"] for r in profile(policy, None, model)["risks"]], [quote])
