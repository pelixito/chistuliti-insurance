"""Отказ только по подтверждённому выбору вне ДТП, без сети."""

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from policy_analysis.analysis import analyze
from test_agent_event_scope import TERMS
from test_agent_gap_candidates import SELECTION
from test_agent_profile_review import Reviewer
from test_retrieval import policy_with_pages


DETAILS = ("Ключевой информационный документ",
           "Раздел I. ЧТО ЗАСТРАХОВАНО?\n«Повреждение» – повреждение транспортного средства "
           "в результате событий, указанных в п.п.6.1.1 Правил.",
           "Раздел II. ЧТО НЕ ЗАСТРАХОВАНО?")
FACTS = {
    "hail": "Град повредил крышу. Только град, ДТП не было, дополнительных опций нет.",
    "vandalism": "Кто-то поцарапал дверь. Полиция зафиксировала умышленное повреждение; "
                 "столкновения и допопции не было.",
    "theft": "Полиция зарегистрировала угон. ДТП не было. Дополнительного покрытия нет.",
}


class ScopeVerdict(unittest.TestCase):
    def examine(self, event="hail", *, details=DETAILS, facts=None, rules=TERMS, change=None,
                policy_only=False, competing=False):
        policy = policy_with_pages("1. Полис КАСКО.", SELECTION, *details)
        doc = policy_with_pages(*rules)
        selected = {"number": "6.1.1", "selection": "accident_only"}
        number = {"hail": "6.1.3", "theft": "6.2", "vandalism": "6.1.2"}[event]
        review = {"event": event, "event_number": number, "accident": "no", "extension": "no",
                  "conflict": False, "relation": "different"}
        if isinstance(change, dict) and ("number" in change or "selection" in change):
            selected.update(change)
        elif change is not None:
            review = change
        model = Reviewer(selected, review)
        model.responses = iter((selected, review, {"decisions": {"R1": True}}))
        pending = {"status": "insufficient_evidence", "message": "Сверьте условия", "verdict": None}
        link = SimpleNamespace(product="kasko", name="Правила", load=lambda: doc)
        clauses = [{"kind": "coverage", "source": {"document_kind": "policy"}}] if competing else []
        with patch("policy_analysis.analysis.read_uploaded_policy", return_value=policy), patch(
                "policy_analysis.analysis.lookup_link", return_value=link), patch(
                "policy_analysis.analysis.select_policy_clauses", side_effect=[clauses, []]), patch(
                "policy_analysis.analysis.run_agent", return_value=pending):
            answer = analyze({"facts": facts or FACTS[event], "event_id": event},
                             lambda: model, policy_only=policy_only)
        return answer, model.requests, policy, doc

    def test_selected_accident_is_not_another_event(self):
        for event, term in (("hail", "град"), ("vandalism", "умышленн"), ("theft", "угон")):
            with self.subTest(event=event):
                reply, calls, policy, rules = self.examine(event)
                self.assertEqual(reply["status"], "decided", reply)
                verdict = reply["verdict"]
                self.assertEqual(verdict["outcome"], "denied")
                self.assertIn("ДТП", verdict["reason"])
                self.assertIn(term, verdict["reason"].lower())
                self.assertIsNone(verdict["limit_rub"])
                self.assertEqual(len(calls), 2)
                self.assertEqual(calls[0]["scope"], "selected_risk")
                self.assertNotIn("facts", calls[0])
                self.assertNotIn(reply["verdict"]["citations"][-1]["quote"],
                                 [x["text"] for x in calls[0]["evidence"]])
                self.assertEqual(calls[1]["scope"], "incident_scope")
                self.assertEqual(calls[1]["selected_event"]["clause_number"], "6.1.1")
                self.assertIn("ДТП", calls[1]["selected_event"]["text"])
                self.assertNotEqual(calls[1]["selected_event"]["clause_number"],
                                    calls[1]["evidence"][-1]["clause_number"])
                self.assertIn(FACTS[event], calls[1]["facts"])
                refs = verdict["citations"]
                self.assertEqual([c["source"]["page"] for c in refs[:2]], [2, 4])
                self.assertGreaterEqual(len(refs), 4)
                for c in refs:
                    source = c["source"]
                    doc = policy if source["document_kind"] == "policy" else rules
                    self.assertIn(c["quote"], doc.pages[source["page"] - 1].text)
                    self.assertTrue(any(c["quote"] == x["text"] for x in
                                        [calls[1]["selected_event"], *calls[1]["evidence"]]))

    def test_no_decision_without_two_matching_records_and_specific_facts(self):
        for config in ({"details": ()}, {"details": (*DETAILS, "7. Дополнительно включено стихийное бедствие.")},
                       {"facts": "Град повредил машину."}, {"facts": "Возможно, " + FACTS["hail"]},
                       {"rules": TERMS[:-2]}, {"policy_only": True}, {"competing": True}):
            with self.subTest(config=config):
                reply, calls, *_ = self.examine(**config)
                self.assertIsNone(reply["verdict"])
                self.assertFalse(any(c.get("scope") == "selected_risk" for c in calls))

    def test_reviewer_disagreement_incomplete_or_extra_answer_cannot_authorize_denial(self):
        accepted = {"event": "hail", "event_number": "6.1.3", "accident": "no", "extension": "no",
                    "conflict": False, "relation": "different"}
        for change in ({"number": "6.1.2"}, {"selection": "unclear"}, {"event": "theft"}, {"accident": "unknown"},
                       {"extension": "yes"}, {"outside": 1}, {"conflict": True}, {"unused": True},
                       {"event_number": "6.1.1"}, {"event_number": "6.1.2"}, {"relation": "same"},
                       {"relation": "unknown"}, {"conflict": 0}):
            with self.subTest(change=change):
                first = bool(change.keys() & {"number", "selection"})
                reply, calls, *_ = self.examine(change=change if first else {**accepted, **change})
                self.assertIsNone(reply["verdict"])
                self.assertEqual(sum(c.get("scope") == "selected_risk" for c in calls), 1)
                self.assertEqual(sum(c.get("scope") == "incident_scope" for c in calls), int(not first))
        for response in ("{", {"approved": True}, {"outside": True}):
            reply, calls, *_ = self.examine(change=response)
            self.assertIsNone(reply["verdict"])
            self.assertEqual(reply["status"], "answered")
            self.assertEqual([x.get("scope") for x in calls], ["selected_risk", "incident_scope", "profile"])
