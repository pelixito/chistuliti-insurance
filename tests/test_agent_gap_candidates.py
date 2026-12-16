"""Сравнение диапазона по умолчанию с явным индивидуальным выбором."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from policy_analysis.profile import profile
from policy_analysis.analysis import analyze
from test_agent_profile_review import Reviewer
from test_policy_analysis import Model
from test_retrieval import policy_with_pages


SELECTION = ("4. Страховые риски — «Повреждение». По риску «Повреждение» договор заключён "
             "в отношении событий, указанных в п.6.1.1 Правил страхования.")
DEFAULT = ("Если договором страхования прямо не предусмотрено иное, договор страхования по риску "
           "«Повреждение» считается заключённым в отношении событий, предусмотренных п.п.6.1.1–6.1.3 "
           "настоящих Правил.")
RULES = ("6.1. «Повреждение» — повреждение машины в результате следующих событий:",
         "6.1.1. Дорожно-транспортного происшествия (ДТП) при управлении допущенным водителем.",
         "6.1.2. Пожара.", "6.1.3. Стихийных явлений природы, а именно града, бури.",
         "6.1.4. Поджога.\n" + DEFAULT)


class RangeAudit(unittest.TestCase):
    def test_existing_denial_is_not_replaced_by_a_gap(self):
        exclusion = "5. Град не покрывается при участии в соревнованиях."
        policy = policy_with_pages("1. Полис КАСКО.", SELECTION, exclusion)
        rules = policy_with_pages(*RULES)
        with patch("policy_analysis.analysis.read_uploaded_policy", return_value=policy), patch(
            "policy_analysis.analysis.lookup_link", return_value=SimpleNamespace(
                product="kasko", name="Правила", load=lambda: rules)
        ), patch("policy_analysis.analysis.reviewed_event_scope") as review:
            answer = analyze({"facts": "Град повредил крышу во время соревнований.", "event_id": "hail"},
                             lambda: Model(["confirmed"]))
        self.assertEqual(answer["verdict"]["outcome"], "denied")
        review.assert_not_called()

    def test_chats_only_explain_reviewed_gap_without_overriding_the_verdict(self):
        policy = policy_with_pages("1. Полис КАСКО.", SELECTION)
        rules = policy_with_pages(*RULES)
        pending = {"status": "insufficient_evidence", "message": "Нет вывода.", "verdict": None}
        for event, facts, approved, status in (
            ("hail", "Град повредил крышу.", True, "answered"),
            ("hail", "Град повредил крышу.", False, "insufficient_evidence"),
            ("hail", "Града не было.", True, "insufficient_evidence"),
            ("theft", "Машину угнали.", True, "insufficient_evidence"),
        ):
            model = Reviewer({"decisions": {"R1": approved}}, None)
            with self.subTest(facts=facts, approved=approved), patch(
                "policy_analysis.analysis.read_uploaded_policy", return_value=policy
            ), patch("policy_analysis.analysis.lookup_link", return_value=SimpleNamespace(
                product="kasko", name="Правила", load=lambda: rules)
            ), patch("policy_analysis.analysis.run_agent", return_value=pending):
                answer = analyze({"facts": facts, "event_id": event}, lambda: model)
                self.assertEqual(answer["status"], status)
                self.assertIsNone(answer["verdict"])
                if status == "answered":
                    self.assertEqual(len(answer["citations"]), 4)
                    self.assertIn("града", answer["message"])
                else:
                    self.assertNotIn("Защита от града", answer["message"])

    def card(self, selection=SELECTION, rules=RULES, approved=True):
        policy = policy_with_pages("1. Полис КАСКО.", selection)
        model = Reviewer({"fields": [], "risks": []}, {"decisions": {"R1": approved}})
        with patch("policy_analysis.profile.ranked_rule_fragments", return_value={}):
            result = profile(policy, policy_with_pages(*rules) if rules else None, model)
        return result, model

    def test_explicit_narrower_selection_has_four_original_sources_and_review(self):
        card, model = self.card()
        risk, = card["risks"]
        self.assertEqual(risk["label"], "Пробел покрытия")
        self.assertIn("град", risk["value"].lower())
        self.assertIn("уточните", risk["value"].lower())
        self.assertNotIn("отказ", risk["value"].lower())
        refs = risk["citations"]
        self.assertEqual([c["source"]["document_kind"] for c in refs], ["policy", "rules", "rules", "rules"])
        self.assertEqual([c["source"]["page"] for c in refs], [2, 5, 2, 4])
        self.assertIn(DEFAULT, refs[1]["quote"])
        self.assertEqual(len(model.requests), 2)
        for ref in refs:
            self.assertTrue(any(ref["quote"] in f["text"] for f in model.requests[-1]["evidence"]))
        self.assertFalse(self.card(approved=False)[0]["risks"])

    def test_no_default_choice_or_unambiguous_difference_no_gap(self):
        for selection, rules in [
            (SELECTION, None), (SELECTION, RULES[:-1]),
            ("4. Страховые риски — «Повреждение».", RULES),
            (SELECTION.replace("п.6.1.1", "п.п.6.1.1–6.1.3"), RULES),
            (SELECTION.replace("п.6.1.1", "п.6.1.3"), RULES),
            (SELECTION + "\n5. Особые условия. Град тоже покрывается.", RULES),
            (SELECTION + "\n5. Дополнительно включён п.6.1.3 Правил.", RULES),
            (SELECTION + "\n5. Полис распространяется также на стихийные явления.", RULES),
            (SELECTION + "\n5. Иные риски включены по приложению.", RULES),
            (SELECTION, RULES[:-1] + (DEFAULT + " Данное правило не применяется к этому договору.",)),
            (SELECTION, RULES[:-1] + ("Неверно. " + DEFAULT,)),
            (SELECTION, RULES[:3] + (RULES[3] + " За отдельную плату.", RULES[4])),
            (SELECTION, RULES + (RULES[3],)),
            (SELECTION, RULES[:-1] + (DEFAULT.replace("Повреждение", "Другое"),)),
            (SELECTION, RULES[:-1] + (DEFAULT.replace("6.1.3", "6.1.2"),)),
            (SELECTION, RULES[:3] + (RULES[3] + " Только за доплату.", RULES[4])),
        ]:
            with self.subTest(selection=selection, rules=rules):
                self.assertFalse(self.card(selection, rules)[0]["risks"])
