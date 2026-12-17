"""Несколько разных событий в одной карточке без сети."""

import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from policy_analysis.profile import profile
from test_agent_event_scope import TERMS
from test_agent_gap_candidates import SELECTION
from test_agent_kasko_selection import TITLE, SUMMARY, END
from test_retrieval import policy_with_pages


POLICY = ("1. Полис КАСКО.", SELECTION, TITLE, SUMMARY, END)


class CardGaps(unittest.TestCase):
    def examine(self, pages=POLICY, terms=TERMS, reject=(), draft=None):
        requests = []
        policy = policy_with_pages(*pages)
        rules = policy_with_pages(*terms) if terms else None

        def invoke(messages):
            data = json.loads(messages[-1].content)
            requests.append(data)
            if "draft" in data:
                result = {"decisions": {row["id"]: row["id"] not in reject for row in data["draft"]}}
            else:
                result = draft or {"fields": [], "risks": []}
            return SimpleNamespace(content=json.dumps(result, ensure_ascii=False))

        with patch("policy_analysis.profile.ranked_rule_fragments", return_value={}):
            card = profile(policy, rules, SimpleNamespace(invoke=invoke))
        gaps = [r for r in card["risks"] if r["label"] == "Пробел покрытия"]
        return gaps, requests, card

    def test_one_selection_supports_distinct_reviewed_gaps(self):
        gaps, requests, _ = self.examine()
        self.assertEqual(len(gaps), 3)
        self.assertEqual(len(requests), 2)
        self.assertEqual([r["id"] for r in requests[1]["draft"]], ["R1", "R2", "R3"])
        for row, term, number in zip(gaps, ("град", "третьих лиц", "угон"), ("6.1.3", "6.1.2", "6.2")):
            self.assertIn(term, row["value"].lower())
            self.assertIn("уточните", row["value"].lower())
            self.assertLessEqual(len(row["value"]), 350)
            refs = row["citations"]
            self.assertEqual(refs[-1]["source"]["clause_number"], number)
            self.assertIn("6.1.1", [c["source"]["clause_number"] for c in refs])
            self.assertEqual({c["source"]["document_kind"] for c in refs}, {"policy", "rules"})
            for c in refs:
                s = c["source"]
                doc = POLICY if s["document_kind"] == "policy" else TERMS
                self.assertIn(c["quote"], doc[s["page"] - 1])
                self.assertTrue(any(c["quote"] in p["text"] and p["page"] == s["page"]
                                    and p["kind"] == s["document_kind"] for p in requests[1]["evidence"]))
        self.assertEqual([c["quote"] for c in gaps[-1]["citations"][:2]], [SELECTION, SUMMARY])
        self.assertIn("отдельн", gaps[-1]["value"])
        self.assertNotIn("по умолчанию", gaps[-1]["value"])
        self.assertEqual(self.examine(reject=("R2",))[0], [gaps[0], gaps[2]])
        self.assertFalse(self.examine(reject=("R1", "R2", "R3"))[0])

    def test_no_theft_from_silence_or_missing_full_summary(self):
        gaps, *_ = self.examine(pages=POLICY[:2])
        self.assertEqual(len(gaps), 2)
        self.assertFalse(any("угон" in r["value"] for r in gaps))
        for pages in (POLICY[:1], POLICY[:-1], (*POLICY[:3], SUMMARY.replace("6.1.1", "6.2"), END),
                      (*POLICY, "7. Особые условия. Все риски включены."),
                      (*POLICY, "8. Дополнительно застрахована кража.")):
            with self.subTest(pages=pages):
                self.assertFalse(self.examine(pages=pages)[0])
        self.assertFalse(self.examine(terms=None)[0])

    def test_each_event_requires_its_own_rule_and_alternative_is_not_assumed(self):
        for i, omitted in ((2, "третьих лиц"), (3, "град"), (5, "угон")):
            with self.subTest(omitted=omitted):
                changed = list(TERMS)
                changed[i] += " Только за доплату." if i != 5 else ""
                if i == 5:
                    changed.pop()
                gaps, *_ = self.examine(terms=changed)
                self.assertEqual(len(gaps), 2)
                self.assertFalse(any(omitted in r["value"] for r in gaps))

    def test_duplicate_exclusion_does_not_replace_other_events(self):
        duplicate = {"label": "Исключения", "value": "Град не входит в выбранное покрытие.",
                     "citations": [{"index": 1, "quote": SELECTION}]}
        _, requests, card = self.examine(draft={"risks": [duplicate, duplicate]})
        self.assertEqual(len(card["risks"]), 3)
        self.assertTrue(all(r["label"] == "Пробел покрытия" for r in requests[1]["draft"]))

    def test_missing_passages_restored_for_review_including_theft_conditions(self):
        # Выдача не содержит раздела I и условий угона. Название риска не заменяет контекст.
        with patch("policy_analysis.profile._profile_fragments",
                   side_effect=lambda doc, *args, **kwargs: {0: doc.clause_fragments[0]}):
            gaps, calls, _ = self.examine()
        self.assertEqual(len(gaps), 3)
        evidence = [p["text"] for p in calls[1]["evidence"]]
        self.assertIn(SUMMARY, evidence)
        self.assertIn(TERMS[-1], evidence)
