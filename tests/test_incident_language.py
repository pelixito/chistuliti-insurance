import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from policy_analysis.analysis import EVENT_QUESTION, analyze
from test_retrieval import policy_with_pages


class IncidentLanguageTests(unittest.TestCase):
    def setUp(self):
        policy = policy_with_pages(
            "2.1. Покрывается ущерб при ДТП и столкновении с препятствием.",
            "2.2. Покрывается ущерб от града.",
        )
        self.start_patch("read_uploaded_policy", return_value=policy)
        self.verdict = self.start_patch(
            "run_agent", return_value={"status": "insufficient_evidence", "verdict": None}
        )
        self.document = self.start_patch(
            "answer_document_question", return_value={"status": "answered", "verdict": None}
        )

    def start_patch(self, name, **kwargs):
        patcher = patch(f"policy_analysis.analysis.{name}", **kwargs)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def send(self, payload, *decisions):
        replies = iter(decisions)
        model = SimpleNamespace(
            invoke=lambda messages: SimpleNamespace(content=json.dumps(next(replies)))
        )
        return analyze(payload, lambda: model)

    def test_explicit_cause_resolves_supported_event(self):
        for facts, event_id in (
            ("Меня притёрли на парковке.", "accident"),
            ("Задел столб.", "accident"),
            ("Вмятины после града, будет выплата?", "hail"),
        ):
            with self.subTest(facts=facts):
                result = self.send({"facts": facts}, {"event_id": "unclear"})
                self.assertEqual(result["event_id"], event_id)
                self.assertEqual(self.verdict.call_args.args[:2], (event_id, facts))
        self.document.assert_not_called()

    def test_damage_without_affirmed_cause_requests_one_clarification(self):
        for facts in (
            "Вмятина.",
            "На двери вмятина.",
            "Помял дверь.",
            "Помял дверь, мне выплатят?",
            "ДТП не было.",
            "Помял дверь. ДТП не было.",
            "Не задел столб, просто заметил вмятину.",
            "Вмятина, может, задел столб.",
            "Вмятина на двери, не знаю откуда. Будет ли выплата?",
        ):
            with self.subTest(facts=facts):
                result = self.send({"facts": facts}, {"event_id": "accident"})
                self.assertEqual(result["status"], "insufficient_evidence")
                self.assertEqual(result["question"], EVENT_QUESTION)
                self.assertIsNone(result["verdict"])
                self.assertEqual(result["case_state"], {"input": {"facts": facts}, "question": EVENT_QUESTION})
        self.verdict.assert_not_called()
        self.document.assert_not_called()

    def test_short_damage_description_can_be_clarified_without_a_model(self):
        facts = "На двери вмятина."
        result = self.send({"facts": facts})
        self.assertEqual(result["question"], EVENT_QUESTION)
        self.assertEqual(result["case_state"]["input"]["facts"], facts)
        self.verdict.assert_not_called()

    def test_cause_answer_resumes_original_case_after_a_document_question(self):
        facts = "Вмятина на двери."
        first = self.send({"facts": facts}, {"event_id": "unclear"})
        self.assertEqual(first["status"], "insufficient_evidence")
        saved = first["case_state"]
        payload = {**saved["input"], "pending_question": saved["question"]}

        question = "Какие документы нужно подать, если притёрли на парковке?"
        answer = self.send({**payload, "message": question})
        self.assertEqual(answer["status"], "answered")
        self.assertNotIn("case_state", answer)
        self.document.assert_called_once()
        self.verdict.assert_not_called()

        message = "Задел столб."
        continued = self.send({**payload, "message": message}, {"kind": "ambiguous"}, {"event_id": "unclear"})
        self.assertEqual(continued["event_id"], "accident")
        self.assertEqual(continued["case_state"]["input"], {
            "facts": facts,
            "event_id": "accident",
            "clarifications": [{"question": EVENT_QUESTION, "answer": message}],
        })
        verdict_facts = self.verdict.call_args.args[1]
        self.assertIn(facts, verdict_facts)
        self.assertIn(message, verdict_facts)

    def test_still_unknown_cause_preserves_original_case(self):
        facts = "Помял дверь."
        result = self.send(
            {"facts": facts, "pending_question": EVENT_QUESTION, "message": "Не знаю."},
            {"kind": "ambiguous"},
        )
        self.assertEqual(result["status"], "insufficient_evidence")
        self.assertEqual(result["case_state"], {"input": {"facts": facts}, "question": EVENT_QUESTION})
        self.verdict.assert_not_called()

    def test_short_cause_is_kept_when_model_calls_it_a_new_case(self):
        facts = "Вмятина на двери."
        message = "Задел столб."
        result = self.send(
            {"facts": facts, "pending_question": EVENT_QUESTION, "message": message},
            {"kind": "new_case", "event_id": "accident"}, {"event_id": "unclear"},
        )
        self.assertEqual(result["event_id"], "accident")
        self.assertEqual(result["case_state"]["input"]["facts"], facts)

    def test_clear_cause_corrects_an_incompatible_model_class(self):
        for facts, model_class, expected in (
            ("Вмятины после града.", "accident", "hail"),
            ("Притёрли на парковке.", "hail", "accident"),
        ):
            with self.subTest(facts=facts):
                result = self.send({"facts": facts}, {"event_id": model_class})
                self.assertEqual(result["event_id"], expected)

    def test_parking_cause_stays_in_current_case_unless_a_new_case_is_explicit(self):
        facts = "Вмятина на двери."
        saved = {"facts": facts, "pending_question": EVENT_QUESTION}
        result = self.send(
            {**saved, "message": "На парковке задел столб."},
            {"kind": "new_case", "event_id": "accident"}, {"event_id": "accident"},
        )
        self.assertEqual(result["case_state"]["input"]["facts"], facts)

        new_facts = "Новый случай: на парковке задел столб."
        result = self.send(
            {**saved, "message": new_facts}, {"kind": "new_case", "event_id": "accident"},
        )
        self.assertEqual(result["case_state"]["input"]["facts"], new_facts)

    def test_short_hail_answer_supplies_cause(self):
        facts = "Вмятины на капоте."
        message = "После града."
        result = self.send(
            {"facts": facts, "pending_question": EVENT_QUESTION, "message": message},
            {"kind": "ambiguous"}, {"event_id": "unclear"},
        )
        self.assertEqual(result["event_id"], "hail")
        self.assertEqual(result["case_state"]["input"]["facts"], facts)

    def test_procedure_question_with_collision_goes_to_document(self):
        facts = "Притёрли на парковке. Какие документы нужно подать?"
        result = self.send({"facts": facts}, {"event_id": "accident"})
        self.assertEqual(result["status"], "answered")
        self.verdict.assert_not_called()

    def test_document_coverage_question_uses_document_route(self):
        for facts in (
            "Входят ли вмятины после града в покрытие по этим правилам?",
            "Покрывает ли полис ситуацию, когда притёрли на парковке?",
            "Покрывает ли КАСКО вмятины?",
        ):
            with self.subTest(facts=facts):
                result = self.send({"facts": facts}, {"event_id": "document_question"})
                self.assertEqual(result["status"], "answered")
        self.verdict.assert_not_called()


if __name__ == "__main__":
    unittest.main()
