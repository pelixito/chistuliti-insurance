"""Контракт диалога после определения события.

analyze принимает существующий запрос чата с PDF и фактами. В ответе остаются
status, verdict, message, question и case_state в действующем формате.
Первое недостающее обстоятельство ведёт к одному вопросу и продолжению того
же случая. Для недостающего PDF используется подсказка о загрузке, для сбоя —
статус error. Объяснение вердикта опирается на проверенный пункт и расчёт.
"""

import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import httpx

from policy_analysis.analysis import EVENT_QUESTION, analyze
from policy_analysis.conditions import LOSS_QUESTION
from test_retrieval import policy_with_pages


class ScriptedModel:
    def __init__(self, *replies):
        self.replies = iter(replies)
        self.calls = []

    def invoke(self, messages):
        self.calls.append(json.loads(messages[-1].content))
        reply = next(self.replies)
        if isinstance(reply, Exception):
            raise reply
        if reply == "filtered":
            return SimpleNamespace(content="", response_metadata={"finish_reason": "blacklist"})
        return SimpleNamespace(content=json.dumps(reply, ensure_ascii=False))


class DialogueResponseTests(unittest.TestCase):
    def send(self, policy, model, **fields):
        payload = {"facts": "Машину побило градом.", "event_id": "hail", **fields}
        with patch("policy_analysis.analysis.read_uploaded_policy", return_value=policy):
            return analyze(payload, lambda: model)

    def test_denial_explanation_cannot_override_the_selected_clause_or_amount(self):
        quote = "3.1. Не возмещаются повреждения во время соревнований."
        policy = policy_with_pages("2.1. Покрывается ущерб от града.", quote)
        model = ScriptedModel({"facts": [
            {"clause_index": 0, "status": "confirmed", "fact": "Покрытие найдено."},
            {"clause_index": 1, "status": "confirmed", "fact": "Будет выплата 90 000 рублей по пункту 9.9."},
        ]})
        result = self.send(policy, model)
        verdict = result["verdict"]
        self.assertEqual((result["status"], verdict["outcome"]), ("decided", "denied"))
        self.assertIn("3.1", verdict["reason"])
        self.assertIn("исключение", verdict["reason"].lower())
        self.assertNotIn("90 000", verdict["reason"])
        self.assertEqual(verdict["quote"], quote)
        self.assertEqual(verdict["citations"][0]["quote"], quote)
        self.assertEqual(verdict["citations"][0]["source"], verdict["source"])
        self.assertIsNone(verdict["limit_rub"])
        self.assertIsNone(verdict["deductible_rub"])
        self.assertIsNone(result["case_state"]["question"])
        self.assertEqual(len(model.calls), 1)

    def test_first_missing_fact_can_be_answered_using_the_ui_contract(self):
        policy = policy_with_pages(
            "2.1. Покрывается ущерб от града.",
            "3.1. Не возмещаются повреждения во время соревнований.",
        )
        question = "Автомобиль участвовал в соревнованиях в момент повреждения?"
        model = ScriptedModel(
            {"facts": [
                {"clause_index": 0, "status": "unknown", "fact": "Нужна точная причина повреждения.",
                 "question": "Повреждения действительно от града?"},
                {"clause_index": 1, "status": "unknown", "fact": "Нужно выяснить участие в соревнованиях.",
                 "question": question + " Кто организовал соревнования?"},
            ]},
            {"kind": "answer"},
            {"facts": [
                {"clause_index": 0, "status": "confirmed", "fact": "Машину побило градом."},
                {"clause_index": 1, "status": "refuted", "fact": "Участия в соревнованиях не было."},
            ]},
        )
        first = self.send(policy, model)
        self.assertEqual(first["status"], "insufficient_evidence")
        self.assertIsNone(first["verdict"])
        self.assertIn("соревнован", first["message"])
        self.assertNotIn("точная причина", first["message"])
        self.assertEqual(first["question"], question)
        state = first["case_state"]
        self.assertEqual(state["question"], question)
        answer = "Нет, машина стояла у дома."
        second = self.send(policy, model, **state["input"], message=answer, pending_question=state["question"])
        self.assertEqual(second["verdict"]["outcome"], "payout")
        self.assertEqual(second["case_state"]["input"]["clarifications"], [{"question": question, "answer": answer}])
        self.assertIn(answer, model.calls[-1]["facts"])
        self.assertEqual(len(model.calls), 3)

    def test_missing_model_question_uses_the_cited_condition(self):
        policy = policy_with_pages("2.1. Покрывается ущерб от града при наличии акта осмотра.")
        model = ScriptedModel({"facts": [
            {"clause_index": 0, "status": "unknown", "fact": "Не хватает сведений."},
        ]})
        result = self.send(policy, model)
        self.assertIn("2.1", result["question"])
        self.assertIn("акта осмотра", result["message"])

    def test_unavailable_fact_does_not_repeat_a_question(self):
        policy = policy_with_pages("2.1. Покрывается ущерб от града при наличии акта осмотра.")
        model = ScriptedModel({"facts": [
            {"clause_index": 0, "status": "unknown", "fact": "Наличие акта осмотра установить не удалось.",
             "question": None},
        ]})
        result = self.send(policy, model)
        self.assertEqual(result["status"], "insufficient_evidence")
        self.assertIn("акта осмотра", result["message"])
        self.assertIsNone(result["case_state"]["question"])

    def test_deductible_question_continues_without_a_new_intent_call(self):
        policy = policy_with_pages("2.1. Покрывается ущерб от града. Безусловная франшиза 15 000 руб.")
        assessment = {"facts": [{"clause_index": 0, "status": "confirmed", "fact": "Град подтверждён."}]}
        model = ScriptedModel(assessment, assessment)
        first = self.send(policy, model)
        self.assertEqual(first["question"], LOSS_QUESTION)
        self.assertIn("15 000", first["message"])
        result = self.send(policy, model, **first["case_state"]["input"],
                           message="Ремонт стоит 10 тысяч рублей.", pending_question=first["question"])
        self.assertEqual(result["verdict"]["outcome"], "denied")
        self.assertIn("10 000", result["verdict"]["reason"])
        self.assertEqual(result["verdict"]["deductible_rub"], 15_000)
        self.assertEqual(len(model.calls), 2)

    def test_missing_rules_edition_asks_for_policy_reference_before_rules_pdf(self):
        policy = policy_with_pages("1. Применяются правила КАСКО.\n2. Угон покрывается.")
        model = ScriptedModel()
        result = self.send(policy, model, event_id="theft", facts="Автомобиль угнали.")
        self.assertEqual(result["status"], "insufficient_evidence")
        self.assertIn("редакци", result["message"])
        self.assertIn("страницу полиса", result["message"])
        self.assertIsNone(result["case_state"]["question"])
        self.assertEqual(model.calls, [])

    def test_known_rules_edition_keeps_attachment_retry_contract(self):
        policy = policy_with_pages("1. Применяются правила КАСКО редакции 1.\n2. Угон покрывается.")
        result = self.send(policy, ScriptedModel(), event_id="theft", facts="Автомобиль угнали.")
        self.assertTrue(result["requires_rules"])
        self.assertIn("редакции 1", result["message"])
        self.assertIsNone(result["case_state"]["question"])
        self.assertEqual(result["case_state"]["input"]["event_id"], "theft")

    def test_no_matching_clause_asks_for_full_policy_and_terms(self):
        policy = policy_with_pages("1.1. Выгодоприобретатель — собственник автомобиля.")
        model = ScriptedModel()
        result = self.send(policy, model)
        self.assertEqual(result["status"], "insufficient_evidence")
        self.assertIsNone(result["verdict"])
        self.assertIn("полный PDF полиса", result["message"])
        self.assertIsNone(result["case_state"]["question"])
        self.assertEqual(model.calls, [])


    def test_filter_during_event_or_turn_classification_is_a_service_error(self):
        policy = policy_with_pages("2.1. Ущерб при столкновении входит в покрытие.")
        for payload in (
            {"facts": "Колесо оторвалось в движении, страховая заплатит?"},
            {"facts": "На двери вмятина.", "pending_question": EVENT_QUESTION,
             "message": "Узнал, что задел столб."},
        ):
            with self.subTest(payload=payload), patch("policy_analysis.analysis.read_uploaded_policy", return_value=policy):
                filtered = SimpleNamespace(content="", response_metadata={"finish_reason": "blacklist"})
                model = SimpleNamespace(invoke=lambda messages: filtered)
                result = analyze(payload, lambda: model)
                self.assertEqual(result["status"], "error")
                self.assertIn("Фильтр GigaChat", result["message"])
                self.assertIsNone(result["verdict"])

    def test_claim_model_filter_is_a_service_problem_without_a_clarification(self):
        policy = policy_with_pages("2.1. Покрывается ущерб от града.")
        result = self.send(policy, ScriptedModel("filtered"))
        self.assertEqual(result["status"], "error")
        self.assertIsNone(result["verdict"])
        self.assertIn("фильтр", result["message"].lower())
        self.assertNotIn("question", result)
        self.assertNotIn("case_state", result)

    def test_service_timeout_preserves_the_ui_retry_contract(self):
        policy = policy_with_pages("2.1. Покрывается ущерб от града.")
        model = ScriptedModel(*[httpx.ReadTimeout("timeout")] * 3)
        with patch("policy_analysis.analysis.sleep"):
            result = self.send(policy, model)
        self.assertEqual(result["status"], "error")
        self.assertIsNone(result["verdict"])
        self.assertTrue(result["retryable"])
        self.assertNotIn("question", result)
        self.assertNotIn("case_state", result)
