import json
import unittest
from unittest.mock import patch

from policy_analysis.agent.verdict_agent import EVENT_QUESTIONS, run_agent
from policy_analysis.analysis import analyze
from policy_analysis.conditions import DATE_QUESTION, LOSS_QUESTION
from policy_analysis.retrieval import SUPPORTED_EVENTS, select_policy_clauses
from test_policy_analysis import Model
from test_retrieval import policy_with_pages


class DraftModel(Model):
    def __init__(self, hint):
        super().__init__(["unknown"])
        self.hint = hint

    def invoke(self, messages):
        reply = super().invoke(messages)
        draft = json.loads(reply.content)
        draft["facts"][0]["question"] = self.hint
        reply.content = json.dumps(draft)
        return reply


class AgentDialogueTests(unittest.TestCase):
    def test_unknown_exclusion_without_topic_points_to_clause_instead_of_restarting_event(self):
        exclusion = "2. ДТП не покрывается на закрытой территории."
        policy = policy_with_pages("1. ДТП покрывается.", exclusion)
        with patch("policy_analysis.analysis.read_uploaded_policy", return_value=policy):
            result = analyze({"facts": "ДТП, столкнулся с оградой.", "event_id": "accident"},
                             lambda: Model(["confirmed", "unknown"]))
        self.assertEqual(result["status"], "insufficient_evidence")
        self.assertIsNone(result["verdict"])
        self.assertNotIn("question", result)
        self.assertIn("исключени", result["message"])
        self.assertEqual(result["citations"][0]["quote"], exclusion)

    def test_specific_question_for_another_exclusion_comes_first(self):
        policy = policy_with_pages("1. ДТП не покрывается на закрытой территории.",
                                   "2. ДТП не покрывается при обоюдной вине.")
        clauses = select_policy_clauses(policy, "accident")
        result = run_agent("accident", "ДТП, столкнулся с фургоном.", clauses,
                           Model(["unknown", "unknown"]), ask_questions=True)
        self.assertIn("обоюдн", result["question"])
        self.assertEqual(result["citations"][0]["source"]["clause_number"], "2")

    def test_questions_cover_all_events(self):
        self.assertEqual(set(EVENT_QUESTIONS), set(SUPPORTED_EVENTS))
        for question in EVENT_QUESTIONS.values():
            self.assertEqual(question.count("?"), 1)

    def test_exclusion_first_and_answer_changes_verdict(self):
        policy = policy_with_pages(
            "1. Угон покрывается.\n2. Угон не покрывается, если страховщику не переданы оба комплекта ключей."
        )
        request = {"event_id": "theft", "facts": "Машину угнали."}
        with patch("policy_analysis.analysis.read_uploaded_policy", return_value=policy):
            pending = analyze(request, lambda: Model(["confirmed", "unknown"]))
            self.assertIn("переда", pending["question"].lower())
            self.assertIn("ключ", pending["question"])
            self.assertIn("ключ", pending["message"])
            self.assertEqual(pending["question"].count("?"), 1)
            request["clarifications"] = [{"question": pending["question"], "answer": "Не передал ни одного."}]
            result = analyze(request, lambda: Model(["confirmed", "confirmed"]))
        self.assertEqual(result["verdict"]["outcome"], "denied")
        self.assertEqual(result["verdict"]["citations"][0]["source"]["clause_number"], "2")

    def test_hint_can_select_an_existing_topic_but_cannot_write_the_question(self):
        policy = policy_with_pages("1. ДТП не покрывается при обоюдной вине или если виновник не установлен.")
        clauses = select_policy_clauses(policy, "accident")
        for hint, expected in [("Установлен ли виновник? Пришлите паспорт?", "виновник"),
                               ("Была ли обоюдная вина?", "обоюдн")]:
            with self.subTest(hint=hint):
                result = run_agent("accident", "ДТП.", clauses, DraftModel(hint), ask_questions=True)
                self.assertIn(expected, result["question"].lower())
                self.assertNotIn("паспорт", str(result))
                self.assertEqual(result["question"].count("?"), 1)

    def test_hint_cannot_invent_a_condition(self):
        clauses = select_policy_clauses(policy_with_pages("1. Ущерб от града покрывается."), "hail")
        result = run_agent("hail", "Был град.", clauses, DraftModel("Кто виновник ДТП?"), ask_questions=True)
        self.assertEqual(result["question"], EVENT_QUESTIONS["hail"])

    def test_key_left_in_car_is_distinct_from_key_handover(self):
        policy = policy_with_pages("1. Угон не покрывается, если в автомобиле остались ключи.")
        clauses = select_policy_clauses(policy, "theft")
        result = run_agent("theft", "Машину угнали.", clauses, Model(["unknown"]), ask_questions=True)
        self.assertIn("в машине", result["question"])
        self.assertNotIn("переда", result["question"].lower())

    def test_no_loop_for_missing_date_amount_or_circumstance(self):
        for term, question, statuses in [
            ("Договор действует с 01.01.2026 по 31.12.2026.", DATE_QUESTION, ["confirmed"]),
            ("Безусловная франшиза составляет 15 000 руб.", LOSS_QUESTION, ["confirmed"]),
            ("Не возмещаются повреждения во время соревнований.", None, ["confirmed", "unknown"]),
        ]:
            with self.subTest(term=term):
                policy = policy_with_pages("1. Ущерб от града покрывается.", "2. " + term)
                request = {"event_id": "hail", "facts": "Был град."}
                with patch("policy_analysis.analysis.read_uploaded_policy", return_value=policy):
                    pending = analyze(request, lambda: Model(statuses))
                    if question:
                        self.assertEqual(pending["question"], question)
                    else:
                        self.assertIn("соревнован", pending["question"])
                    request["clarifications"] = [{"question": pending["question"], "answer": "Не знаю."}]
                    result = analyze(request, lambda: Model(statuses))
                    self.assertIsNone(result["verdict"])
                    self.assertNotIn("question", result)
                    self.assertTrue(result["message"])

    def test_no_question_when_review_fails_or_questions_disabled(self):
        clauses = select_policy_clauses(policy_with_pages("1. Град покрывается."), "hail")
        with patch("policy_analysis.agent.verdict_agent.verify_model_answer", return_value=False):
            for status, ask in [("confirmed", True), ("unknown", False)]:
                result = run_agent("hail", "Был град.", clauses, Model([status]), ask_questions=ask)
                self.assertNotIn("question", result)
                self.assertIsNone(result["verdict"])
