import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from policy_analysis.analysis import analyze
from policy_analysis.profile import profile
from test_agent_event_scope import TERMS
from test_agent_gap_candidates import DEFAULT
from test_agent_kasko_card_gaps import POLICY
from test_retrieval import policy_with_pages


class EqualDocuments(unittest.TestCase):
    def test_default_paragraph_has_page_without_previous_number(self):
        body = "6.1.4. Поджог.\nПродолжение предыдущего пункта.\n  " + DEFAULT
        rules = policy_with_pages(*TERMS[:4], body, *TERMS[5:])
        previous, general = [f for f in rules.clause_fragments if f.source.page_number == 5]
        self.assertEqual(previous.source.clause_number, "6.1.4")
        self.assertIn("Продолжение", previous.text)
        self.assertIsNone(general.source.clause_number)
        self.assertEqual(general.text, DEFAULT)
        self.assertEqual(rules.clause_fragments[-1].source.clause_number, "6.2")

    def test_numbered_default_and_normal_continuation_keep_number(self):
        for line in ("7.5. " + DEFAULT, "7.5.\n" + DEFAULT, "7.5. Условие.\nЕсли договором не предусмотрено иное, оно действует."):
            part, = policy_with_pages(line).clause_fragments
            self.assertEqual(part.source.clause_number, "7.5")

    def test_same_passages_and_review_in_both_modes(self):
        policy, rules = policy_with_pages(*POLICY), policy_with_pages(*TERMS)
        initial = []
        for enabled in (False, True):
            calls = []

            def invoke(messages):
                data = json.loads(messages[-1].content)
                calls.append(data)
                if "draft" in data:
                    reply = {"decisions": {row["id"]: True for row in data["draft"]}}
                else:
                    initial.append(data["passages"])
                    item = next(p for p in data["passages"] if p["kind"] == "policy" and "КАСКО" in p["text"])
                    reply = {"fields": [{"label": "Вид страхования", "value": "КАСКО",
                                         "citations": [{"index": item["index"], "quote": item["text"]}]}]}
                    self.assertEqual("coverage_gaps" in messages[0].content, enabled)
                return SimpleNamespace(content=json.dumps(reply))

            card = profile(policy, rules, SimpleNamespace(invoke=invoke), audit_enabled=enabled)
            self.assertEqual(len(calls), 2)
            self.assertEqual(card["status"], "ok")
            gaps = [r for r in card["risks"] if r["label"] == "Пробел покрытия"]
            self.assertEqual(len(gaps), 3 if enabled else 0)
            for gap in gaps[:2]:
                ref, = [c for c in gap["citations"] if DEFAULT in c["quote"]]
                self.assertIsNone(ref["source"]["clause_number"])
        self.assertEqual(initial[0], initial[1])
        self.assertEqual({p["kind"] for p in initial[0]}, {"rules", "policy"})

    def test_web_payload_cannot_disable_audit_and_rules_stay_linked(self):
        policy, rules = policy_with_pages(*POLICY), policy_with_pages(*TERMS)
        link = SimpleNamespace(product="kasko", name="Правила", load=lambda: rules)
        with patch("policy_analysis.analysis.read_uploaded_policy", return_value=policy), \
                patch("policy_analysis.analysis.lookup_link", return_value=link), \
                patch("policy_analysis.analysis.select_policy_clauses", return_value=[]), \
                patch("policy_analysis.analysis.reviewed_scope_verdict", return_value={
                    "status": "insufficient_evidence", "question": "Было ДТП?", "verdict": None,
                }) as review:
            request = {"event_id": "hail", "facts": "Град помял крышу.", "audit_enabled": False}
            self.assertEqual(analyze(request, object)["question"], "Было ДТП?")
            self.assertIs(review.call_args.args[1], rules)
            answer = analyze(request, object, audit_enabled=False)
            self.assertNotIn("question", answer)
            review.assert_called_once()
