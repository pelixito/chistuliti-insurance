import json
import unittest
from unittest.mock import patch

from policy_analysis.analysis import analyze, read_linked_rules
from policy_analysis.document_questions import answer_document_question
from test_document_questions import DocumentModel
from test_policy_analysis import Model
from test_public_rules import POLICY
from test_retrieval import policy_with_pages


class EvidenceTests(unittest.TestCase):
    def test_rejected_coverage_does_not_erase_a_separate_missing_fact(self):
        policy = policy_with_pages("1. ДТП покрывается.\n2. ДТП не покрывается при обоюдной вине участников ДТП.")
        with patch("policy_analysis.analysis.read_uploaded_policy", return_value=policy), patch(
            "policy_analysis.agent.verdict_agent.verify_model_answer", return_value=False
        ):
            result = analyze({"facts": "Попал в ДТП.", "event_id": "accident"},
                             lambda: Model(["confirmed", "unknown"]))
        self.assertIsNone(result["verdict"])
        self.assertIn("обоюдн", result["question"])

    def test_title_does_not_override_registered_hash(self):
        attachment = policy_with_pages("ПРАВИЛА КАСКО\nРедакция 13.05.2025\nСтраховщик: СПАО «Ингосстрах»")
        with patch("policy_analysis.analysis.read_uploaded_policy", return_value=attachment):
            self.assertIsNone(read_linked_rules(policy_with_pages(POLICY), {"rules_document": {}}))

    def test_parking_condition_requires_collision_not_motion(self):
        policy = policy_with_pages("1. Покрывается повреждение на парковке при столкновении с другим автомобилем.")
        with patch("policy_analysis.analysis.read_uploaded_policy", return_value=policy):
            answer = analyze({"facts": "На парковке мне помяли дверь."}, lambda: Model(["unknown"], "parking"))
        self.assertIn("друг", answer["question"])
        self.assertIn("автомобил", answer["question"])

    def test_review_keeps_original_question_and_document_kind(self):
        question = "Меня задели на парковке."
        policy = policy_with_pages("1. Парковка.")
        rules = policy_with_pages("2. Ущерб на парковке покрывается при столкновении.")
        def draft(data):
            hit = next(p for p in data["passages"] if p["clause_number"] == "2")
            self.assertEqual(hit["kind"], "rules")
            return {"status": "answered", "answer": "Важно проверить факт столкновения.",
                    "question": "Было ли столкновение?", "citations": [{"index": hit["index"], "quote": hit["text"]}]}
        model = DocumentModel(draft)
        model.calls.append(None)
        answer_document_question(policy, question, model, mode="case", rules=rules)
        review = json.loads(model.calls[-1][-1].content)
        self.assertEqual(review["question"], question)
        self.assertEqual(review["evidence"][0]["kind"], "rules")

    def test_incorrect_evidence_is_not_a_request_to_repeat_known_damage(self):
        policy = policy_with_pages("1. Покрывается ущерб от града.")
        class WrongSource(Model):
            def invoke(self, messages):
                response = super().invoke(messages)
                result = json.loads(response.content)
                if "facts" in result:
                    result["facts"][0]["evidence"] = "Покрывается ущерб от града."
                    response.content = json.dumps(result)
                return response
        with patch("policy_analysis.analysis.read_uploaded_policy", return_value=policy):
            answer = analyze({"facts": "Град помял крышу.", "event_id": "hail"}, lambda: WrongSource(["confirmed"]))
        self.assertIsNone(answer["verdict"])
        self.assertNotIn("question", answer)
        self.assertIn("провер", answer["message"])
