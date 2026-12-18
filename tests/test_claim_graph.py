"""Контроль развилок проверки события без сети и внешней модели."""

import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from policy_analysis import analysis
from test_policy_analysis import Model
from test_retrieval import policy_with_pages


class ClaimGraphTests(unittest.TestCase):
    def run_path(self, *, selection=None, clauses=None, expired=False, event="hail", result=None):
        model = analysis.WebModel(Model([]))
        if expired:
            model.deadline = 0
        claim = analysis.Claim(
            event_id=event, facts="Машина повреждена.", clauses=clauses or [],
            policy=policy_with_pages("1. Полис КАСКО."), rules=policy_with_pages("1. Правила."),
            model=model, compare_scope=True, case_facts={}, basis=None,
        )
        pending = {"status": "insufficient_evidence", "verdict": None}
        with patch.object(analysis, "reviewed_scope_verdict", return_value=selection), patch.object(
            analysis, "run_agent", return_value=result or pending
        ), patch.object(analysis, "reviewed_event_scope", return_value=None):
            updates = list(analysis.CLAIM_GRAPH.stream({"claim": claim, "result": None}, stream_mode="updates"))
        return [next(iter(step)) for step in updates], next(iter(updates[-1].values()))["result"]

    def test_selected_answer_and_question_finish_without_second_verdict(self):
        for ready in ({"status": "decided", "verdict": {"citations": [{"quote": "п. 4"}]}},
                      {"status": "answered"}, {"status": "insufficient_evidence", "question": "Было ДТП?"}):
            self.assertEqual(self.run_path(selection=ready), (["selection"], ready))

    def test_only_unresolved_cases_can_use_remaining_budget(self):
        for expired, expected in ((True, ["selection", "assess", "cite"]),
                                  (False, ["selection", "assess", "review", "cite"])):
            path, answer = self.run_path(expired=expired, clauses=[{"kind": "exclusion"}])
            self.assertEqual(path, expected)
            self.assertEqual(answer["status"], "insufficient_evidence")

    def test_no_clauses_keeps_the_message_if_review_has_no_answer(self):
        path, answer = self.run_path()
        self.assertEqual(path, ["selection", "review", "cite"])
        self.assertIn("не найдены условия", answer["message"])

    def test_direct_coverage_preserves_question_or_error(self):
        clauses = [{"kind": "coverage", "source": {"document_kind": "policy"}}]
        for result in ({"status": "insufficient_evidence", "question": "Какова сумма ущерба?"},
                       {"status": "error", "message": "Сбой", "verdict": None}):
            self.assertEqual(self.run_path(clauses=clauses, result=result), (["assess", "cite"], result))

    def test_web_analysis_uses_graph_and_does_not_mix_concurrent_claims(self):
        def check(index):
            reply = analysis.analyze({"event_id": "accident", "facts": f"Попал в ДТП. Ущерб {index} руб."},
                                     lambda: Model(["confirmed"]))
            return reply["verdict"]["loss_rub"]

        with patch.object(analysis, "read_uploaded_policy", return_value=policy_with_pages("1. ДТП покрывается.")), \
                patch.object(analysis.CLAIM_GRAPH, "invoke", wraps=analysis.CLAIM_GRAPH.invoke) as invoke, \
                ThreadPoolExecutor(max_workers=2) as pool:
            amounts = list(range(12000, 12008))
            self.assertEqual(list(pool.map(check, amounts)), amounts)
            self.assertEqual(invoke.call_count, len(amounts))

    def test_log_shows_only_executed_nodes(self):
        policy = policy_with_pages("1. ДТП покрывается.")
        with patch.object(analysis, "read_uploaded_policy", return_value=policy), \
                self.assertLogs("policy_analysis.analysis", level="INFO") as logs:
            analysis.analyze({"event_id": "accident", "facts": "Попал в ДТП."}, lambda: Model(["confirmed"]))
        self.assertEqual([row.getMessage() for row in logs.records], ["LangGraph: assess", "LangGraph: cite"])
