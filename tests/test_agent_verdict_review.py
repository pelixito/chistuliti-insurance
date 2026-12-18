"""Проверка фактов и решений по отдельным пунктам через analyze, без сети."""

import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from policy_analysis.analysis import analyze
from test_retrieval import policy_with_pages


COVER = "1. ДТП покрывается."
COMPETITION = "2. ДТП не покрывается во время соревнований."
FAULT = "3. ДТП не покрывается при обоюдной вине."
FACTS = "Попал в ДТП. Я участвовал в соревнованиях."


def item(index, status, evidence="Попал в ДТП.", fact="Проверка обстоятельств."):
    return {"clause_index": index, "status": status, "evidence": evidence, "fact": fact}


class VerdictModel:
    def __init__(self, draft, review):
        self.replies = iter((draft, review))
        self.requests = []

    def invoke(self, messages):
        self.requests.append(json.loads(messages[-1].content))
        reply = next(self.replies)
        return SimpleNamespace(content=reply if isinstance(reply, str) else json.dumps(reply))


class VerdictReviewTests(unittest.TestCase):
    def test_reference_to_an_exclusion_alone_cannot_decide_either_outcome(self):
        from policy_analysis.agent.verdict_agent import resolve_assessments
        texts = ["Не являются страховыми случаями события, указанные в п.3.5 Правил страхования.",
                 "2. Не являются страховыми случаями события, перечисленные в пункте 8.2 Правил."]
        for text in texts:
            for status in ("confirmed", "refuted"):
                with self.subTest(text=text, status=status):
                    exclusion = {"kind": "exclusion", "quote": text, "source": {"document_kind": "policy"},
                                 "deductible_rub": None, "limit_rub": None}
                    clauses = [{**exclusion, "kind": "coverage", "quote": COVER}, exclusion]
                    assessments = {0: item(0, "confirmed"), 1: item(1, status)}
                    reply = resolve_assessments(clauses, assessments, {}, True)
                    self.assertIsNone(reply["verdict"])
                    self.assertEqual(reply["citations"][0]["quote"], text)
                    self.assertIn("отсылк", reply["message"].lower())
                    clauses.append({**exclusion, "quote": COMPETITION})
                    assessments[2] = item(2, "confirmed", "Участие в соревнованиях.")
                    self.assertEqual(resolve_assessments(clauses, assessments, {}, True)["verdict"]["quote"],
                                     COMPETITION)

    def evaluate(self, draft, review, *, pages=(COVER, COMPETITION), facts=FACTS, turns=()):
        policy = policy_with_pages(*pages)
        model = VerdictModel({"facts": draft} if isinstance(draft, list) else draft, review)
        payload = {"facts": facts, "event_id": "accident", "clarifications": list(turns)}
        with patch("policy_analysis.analysis.read_uploaded_policy", return_value=policy):
            answer = analyze(payload, lambda: model)
        return answer, model.requests

    def test_confirmed_exclusion_survives_an_unrelated_bad_conclusion_and_unknown(self):
        draft = [item(2, "confirmed", "Я участвовал в соревнованиях.", "Были соревнования."),
                 item(0, "confirmed", fact="Ошибка в выводе о покрытии."), item(1, "unknown")]
        result, calls = self.evaluate(draft, {"decisions": {"0": False, "2": True}},
                                      pages=(COVER, FAULT, COMPETITION))
        self.assertEqual(result["status"], "decided", result)
        verdict = result["verdict"]
        self.assertEqual(verdict["outcome"], "denied")
        self.assertEqual(verdict["reason"], "Были соревнования.")
        self.assertEqual(verdict["citations"][0]["quote"], COMPETITION)
        self.assertEqual(verdict["source"]["page"], 3)
        self.assertNotIn("Ошибка в выводе", str(result))
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[1]["scope"], "verdict")
        self.assertEqual(set(calls[1]["draft"]), {"0", "2"})
        self.assertEqual(calls[1]["user_statements"], FACTS)
        self.assertEqual(calls[1]["evidence"], calls[0]["clauses"])
        self.assertEqual(calls[1]["evidence"][2]["document_kind"], "policy")

    def test_reviewed_refutation_is_required_for_payment(self):
        facts = "Попал в ДТП. Я не участвовал в соревнованиях."
        draft = [item(0, "confirmed"), item(1, "refuted", "Я не участвовал в соревнованиях.")]
        result, _ = self.evaluate(draft, {"decisions": {"1": True, "0": True}}, facts=facts)
        self.assertEqual(result["status"], "decided", result)
        self.assertEqual(result["verdict"]["outcome"], "payout")
        for decisions in ({"0": True, "1": False}, {"0": False, "1": True}):
            with self.subTest(decisions=decisions):
                result, _ = self.evaluate(draft, {"decisions": decisions}, facts=facts)
                self.assertEqual(result["status"], "insufficient_evidence", result)
                self.assertIsNone(result["verdict"])
                if not decisions["1"]:
                    self.assertEqual(result["citations"][0]["quote"], COMPETITION)

    def test_rejected_denial_and_original_unknown_preserve_specific_question(self):
        draft = [item(0, "confirmed"), item(1, "confirmed", "Я участвовал в соревнованиях.",
                                           "Непроверенный отказ."), item(2, "unknown")]
        result, _ = self.evaluate(draft, {"decisions": {"0": True, "1": False}},
                                  pages=(COVER, COMPETITION, FAULT))
        self.assertIsNone(result["verdict"])
        self.assertNotIn("Непроверенный", str(result))
        self.assertIn("обоюдн", result["question"])
        self.assertEqual(result["citations"][0]["quote"], FAULT)

    def test_review_cannot_confirm_facts_from_question_or_document(self):
        question = "Машина участвовала в соревнованиях в момент происшествия?"
        turns = [{"question": question, "answer": "Не знаю."}]
        for invalid in (question, COMPETITION, "Да", "пал в ДТП"):
            with self.subTest(invalid=invalid):
                draft = [item(0, "confirmed"), item(1, "confirmed", invalid)]
                result, calls = self.evaluate(draft, {"approved": True}, facts="Попал в ДТП. Дата известна.",
                                              turns=turns)
                self.assertIsNone(result["verdict"])
                self.assertEqual(set(calls[1]["draft"]), {"0"})
                self.assertIn(question, calls[1]["question"])
                self.assertNotIn(question, calls[1]["user_statements"])
                self.assertIn("Не знаю.", calls[1]["user_statements"])

    def test_negation_cannot_be_cut_from_user_evidence(self):
        for facts, excerpt in [
            ("Попал в ДТП. Я не участвовал в соревнованиях.", "участвовал в соревнованиях"),
            ("Попал в ДТП. Соревнований не было.", "Соревнований"),
            ("Попал в ДТП. Возможно, я участвовал в соревнованиях.", "я участвовал в соревнованиях"),
            ("Попал в ДТП. Я не участвовал в соревнованиях.", "Я не участвовал в соревнованиях."),
        ]:
            with self.subTest(facts=facts, excerpt=excerpt):
                result, _ = self.evaluate([item(0, "confirmed"), item(1, "confirmed", excerpt)],
                                          {"approved": True}, facts=facts)
                self.assertIsNone(result["verdict"], result)

    def test_partial_or_malformed_review_blocks_both_outcomes(self):
        for review in (
            {"decisions": {"1": True}}, {"decisions": {"0": True, "2": True}},
            {"decisions": {"0": True, "1": True, "2": False}},
            {"decisions": {"0": True, "1": 1}}, {"decisions": {"0": True, "1": "true"}},
            {"decisions": [True, True]}, {"approved": True, "decisions": {"0": True, "1": True}},
            '{"decisions":{"0":true,"1":false,"1":true}}', '{"approved":false,"approved":true}',
            '{"decisions":', {"approved": 1}, {"approved": False},
        ):
            with self.subTest(review=review):
                result, _ = self.evaluate([item(0, "confirmed"), item(1, "confirmed", FACTS)], review)
                self.assertEqual(result["status"], "insufficient_evidence", result)

    def test_confirmed_and_refuted_must_agree_with_the_described_condition(self):
        for exclusion, status, evidence in [
            (COMPETITION, "refuted", "Я участвовал в соревнованиях."),
            (COMPETITION, "confirmed", "Это случилось вне соревнований."),
            (COMPETITION, "refuted", "Попал в ДТП."),
            (COMPETITION, "confirmed", "Возможно, я участвовал в соревнованиях."),
            (FAULT, "confirmed", "Обоюдной вины не было."),
            (FAULT, "refuted", "Установлена обоюдная вина."),
        ]:
            with self.subTest(status=status, evidence=evidence):
                result, _ = self.evaluate([item(0, "confirmed"), item(1, status, evidence)],
                                          {"approved": True}, pages=(COVER, exclusion),
                                          facts="Попал в ДТП. " + evidence)
                self.assertIsNone(result["verdict"], result)

    def test_a_short_answer_is_tied_to_its_question(self):
        question = "Машина участвовала в соревнованиях в момент происшествия?"
        for asked, status, outcome in [
            (question, "confirmed", None), (question, "refuted", "payout"),
            ("Установили ли обоюдную вину участников ДТП?", "refuted", None),
        ]:
            with self.subTest(question=asked, status=status):
                result, _ = self.evaluate([item(0, "confirmed"), item(1, status, "Нет.")],
                                          {"approved": True}, facts="Попал в ДТП.",
                                          turns=[{"question": asked, "answer": "Нет."}])
                self.assertEqual((result["verdict"] or {}).get("outcome"), outcome)

    def test_repeated_draft_keys_or_indices_cannot_select_an_outcome(self):
        valid = json.dumps(item(0, "confirmed"))
        duplicate = valid.replace('"status":', '"status":"unknown","status":')
        for draft in ['{"facts":[' + duplicate + ']}', '{"facts":[],"facts":[' + valid + ']}',
                      [item(0, "confirmed"), item(0, "refuted")], [item(False, "confirmed")]]:
            with self.subTest(draft=draft):
                result, calls = self.evaluate(draft, {"approved": True}, pages=(COVER,))
                self.assertIsNone(result["verdict"])
                self.assertEqual(len(calls), 1)

    def test_single_clause_can_use_its_own_index_and_unknown_needs_no_review(self):
        result, calls = self.evaluate([item(0, "confirmed")], {"decisions": {"0": True}}, pages=(COVER,))
        self.assertEqual(result["status"], "decided", result)
        self.assertEqual(len(calls), 2)
        result, calls = self.evaluate([item(0, "unknown")], None, pages=(COMPETITION,))
        self.assertIsNone(result["verdict"])
        self.assertEqual(len(calls), 1)
