import json
import unittest
from time import monotonic
from types import SimpleNamespace
from unittest.mock import Mock, patch

from policy_analysis.analysis import WebModel, analyze
from policy_analysis.document_questions import answer_document_question
from test_retrieval import policy_with_pages


QUESTION = "Как записаться на обследование?"
QUOTE = 'Нужно направление из клиники "Луч".'
APPROVAL = '{"approved":true}'


def draft(*, index=0, quote=QUOTE):
    return json.dumps({"status": "answered", "answer": QUOTE,
                       "citations": [{"index": index, "quote": quote}]}, ensure_ascii=False)


def replies(*contents):
    return SimpleNamespace(invoke=Mock(side_effect=[SimpleNamespace(content=text) for text in contents]))


class QuestionFormatTests(unittest.TestCase):
    def setUp(self):
        self.policy = policy_with_pages("1. " + QUOTE)

    def assert_missing(self, answer):
        self.assertEqual(answer["status"], "insufficient_evidence")
        self.assertIsNone(answer["verdict"])
        self.assertNotIn("citations", answer)
        self.assertNotIn(QUOTE, answer["message"])

    def test_whole_fence_keeps_linked_rule_and_review(self):
        policy = policy_with_pages("1. Полис ДМС.")
        for language in ("json", "JSON", ""):
            with self.subTest(language=language), patch("policy_analysis.document_questions.ranked_rule_fragments",
                                                       return_value={}):
                model = replies(f"  ```{language}\r\n{draft(index=1)}\r\n```\n", APPROVAL)
                answer = answer_document_question(policy, QUESTION, model, mode="case", rules=self.policy)
                self.assertEqual(answer["status"], "answered")
                self.assertEqual(answer["message"], QUOTE)
                self.assertEqual(answer["citations"][0]["source"]["document_kind"], "rules")
                self.assertEqual(model.invoke.call_count, 2)
                review = json.loads(model.invoke.call_args.args[0][-1].content)
                self.assertEqual(review["evidence"], [{"kind": "rules", "text": QUOTE}])

    def test_malformed_draft_stops_when_budget_is_unknown(self):
        body = draft()
        for content in (
            None, "", "   ", [], "null", f"[{body}]", body[:-1], body + body, "Ответ " + body,
            f"```json\n{body}", f"```\n{body}\n```\nпояснение", f"```python\n{body}\n```",
            '{"status":"insufficient_evidence",' + body[1:], '{"other":NaN,' + body[1:],
            body.replace('"index":', '"index":1,"index":'), "[" * 1500 + "]" * 1500,
        ):
            with self.subTest(content=str(content)[:80]):
                model = replies(content)
                self.assert_missing(answer_document_question(self.policy, QUESTION, model))
                model.invoke.assert_called_once()

    def test_fenced_draft_does_not_bypass_quote_check(self):
        model = replies(f"```json\n{draft(quote='Направление не нужно.')}\n```")
        self.assert_missing(answer_document_question(self.policy, QUESTION, model))
        model.invoke.assert_called_once()

    def test_review_must_unambiguously_approve(self):
        for approval in (None, "", "{}", '{"approved":false}', '{"approved":false,"approved":true}',
                         '{"approved":1}', APPROVAL + " нет", '{"approved":true,"other":true}'):
            with self.subTest(approval=approval):
                model = replies(draft(), approval)
                self.assert_missing(answer_document_question(self.policy, QUESTION, model))
                self.assertEqual(model.invoke.call_count, 2)

    def test_scenarios_also_require_a_valid_review(self):
        scenarios = '{"covered":[{"text":"Пример с направлением.","index":0}],"excluded":[]}'
        for review, status in ((f"```json\n{APPROVAL}\n```", "answered"),
                               ('{"approved":false,"approved":true}', "insufficient_evidence")):
            with self.subTest(review=review):
                model = replies(scenarios, review)
                answer = answer_document_question(self.policy, QUESTION, model, mode="scenario_set")
                self.assertEqual(answer["status"], status)
                self.assertEqual(model.invoke.call_count, 2)

    def test_analyze_does_not_return_technical_error_for_incomplete_json(self):
        model = replies('{"event_id":"document_question"}', draft()[:-1], "")
        with patch("policy_analysis.analysis.read_uploaded_policy", return_value=self.policy):
            answer = analyze({"facts": QUESTION}, lambda: model, policy_only=True)
        self.assert_missing(answer)
        self.assertEqual(model.invoke.call_count, 3)

    def test_analyze_dms_retries_only_the_draft_with_same_linked_passages(self):
        policy = policy_with_pages("1. Полис ДМС.")
        model = replies('{"event_id":"document_case"}', draft(index=1)[:-1], draft(index=1), APPROVAL)
        with (
            patch("policy_analysis.analysis.read_uploaded_policy", return_value=policy),
            patch("policy_analysis.analysis.read_linked_rules", return_value=self.policy),
            patch("policy_analysis.analysis.lookup_link", return_value=None),
            patch("policy_analysis.document_questions.ranked_rule_fragments", return_value={}) as search,
        ):
            answer = analyze({"facts": QUESTION, "pdf_base64": "stub"}, lambda: model)
        self.assertEqual(answer["status"], "answered")
        self.assertIsNone(answer["verdict"])
        self.assertEqual(answer["citations"][0]["source"]["document_kind"], "rules")
        search.assert_called_once()
        self.assertEqual(model.invoke.call_count, 4)
        first, retry = [call.args[0][-1].content for call in model.invoke.call_args_list[1:3]]
        self.assertEqual(first, retry)
        self.assertEqual(json.loads(first)["mode"], "case")

    def test_one_format_retry_keeps_inputs_and_requires_review(self):
        broken = '{"answer":"не пересылай этот черновик'
        for approval, status in ((APPROVAL, "answered"), ('{"approved":false}', "insufficient_evidence")):
            with self.subTest(approval=approval):
                client = replies(broken, draft(), approval)
                answer = answer_document_question(self.policy, QUESTION, WebModel(client))
                self.assertEqual(answer["status"], status)
                first, retry, review = [call.args[0] for call in client.invoke.call_args_list]
                self.assertEqual(first[-1], retry[-1])
                self.assertTrue(retry[0].content.startswith(first[0].content))
                self.assertNotEqual(first[0].content, retry[0].content)
                self.assertNotIn("пересылай", retry[0].content)
                self.assertEqual(json.loads(review[-1].content)["draft"]["answer"], QUOTE)

    def test_retry_cannot_skip_quote_validation_or_exceed_its_limit(self):
        for content in (None, draft(quote="Можно без направления.")):
            with self.subTest(content=content):
                client = replies(None, content)
                self.assert_missing(answer_document_question(self.policy, QUESTION, WebModel(client)))
                self.assertEqual(client.invoke.call_count, 2)

    def test_no_retry_for_missing_evidence_or_when_review_might_not_fit(self):
        for content, seconds in (("", 12), ('{"status":"insufficient_evidence"}', 35),
                                 (draft(quote="Можно без направления."), 35)):
            with self.subTest(content=content):
                client = replies(content)
                model = WebModel(client, timeout=8)
                model.deadline = monotonic() + seconds
                self.assert_missing(answer_document_question(self.policy, QUESTION, model))
                client.invoke.assert_called_once()

    def test_transport_timeout_is_still_the_callers_responsibility(self):
        model = SimpleNamespace(invoke=Mock(side_effect=TimeoutError))
        with self.assertRaises(TimeoutError):
            answer_document_question(self.policy, QUESTION, model)

    def test_retry_spending_review_budget_cannot_release_an_unchecked_answer(self):
        model = replies("", draft())
        model.deadline, model.timeout = 35, 8
        with patch("policy_analysis.document_questions.monotonic", side_effect=[10, 30]):
            self.assert_missing(answer_document_question(self.policy, QUESTION, model))
        self.assertEqual(model.invoke.call_count, 2)
