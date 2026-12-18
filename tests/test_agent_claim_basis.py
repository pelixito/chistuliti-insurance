"""Вымышленные условия КАСКО, без сети и внешней модели."""

import json
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

from policy_analysis.analysis import analyze
from test_retrieval import policy_with_pages


SELECTION = (
    "2. Страховые риски – «Повреждение». По риску «Повреждение» настоящий договор "
    "заключён в отношении событий, указанных в п.6.1.3 Правил страхования."
)
RULES = (
    "6.1. «Повреждение» — повреждение машины в результате следующих событий из числа "
    "предусмотренных договором страхования:\n"
    "6.1.3. Дорожно-транспортного происшествия (ДТП) при управлении допущенным водителем.\n"
    "6.1.30. Града, урагана."
)


class ClaimModel:
    def __init__(self, *, approved=True, exclusion="refuted", event="accident"):
        self.approved = approved
        self.exclusion = exclusion
        self.event = event
        self.clauses = []
        self.review = None

    def invoke(self, messages):
        content = messages[-1].content
        if not content.startswith("{"):
            reply = {"event_id": self.event}
        elif "required_clause_indices" in (data := json.loads(content)):
            self.clauses = data["clauses"]
            reply = {"facts": [
                {"clause_index": clause["index"], "fact": "Оценка условия.",
                 "status": "confirmed" if clause["kind"] == "coverage" else self.exclusion,
                 "evidence": data["user_statements"]}
                for clause in self.clauses
            ]}
        else:
            self.review = data
            reply = {"approved": self.approved}
        return SimpleNamespace(content=json.dumps(reply))


class ClaimBasisTests(unittest.TestCase):
    def check_case(self, selection=SELECTION, rules=RULES, *, policy_only=False,
                   facts="Допущенный водитель попал в ДТП. Повреждён капот.", **options):
        policy = policy_with_pages("1. Полис КАСКО.", selection)
        document = replace(policy_with_pages("1. Правила.", "2. Определения.", rules),
                           document_id="b" * 64, source="terms.pdf", source_url="/verified/terms.pdf")
        link = SimpleNamespace(product="kasko", name="Правила", load=lambda: document)
        model = ClaimModel(**options)
        with patch("policy_analysis.analysis.read_uploaded_policy", return_value=policy), patch(
            "policy_analysis.analysis.lookup_link", return_value=link
        ):
            answer = analyze({"facts": facts}, lambda: model, policy_only=policy_only)
        return answer, model

    def test_selected_subclause_is_assessed_and_cited_together_with_policy(self):
        result, model = self.check_case()
        self.assertEqual(result["status"], "decided", result)
        verdict = result["verdict"]
        self.assertEqual(verdict["outcome"], "payout")
        self.assertEqual(verdict["quote"], SELECTION)
        refs = verdict["citations"]
        self.assertEqual([(c["source"]["document_kind"], c["source"]["page"], c["source"]["clause_number"])
                          for c in refs], [("policy", 2, "2"), ("rules", 3, "6.1"), ("rules", 3, "6.1.3")])
        for item in refs[1:]:
            self.assertIn(item["quote"], RULES)
            self.assertEqual(item["source"]["document_id"], "b" * 64)
            self.assertEqual(item["source"]["pdf_url"], "/verified/terms.pdf")
        self.assertEqual(model.review["evidence"], model.clauses)
        self.assertEqual(model.clauses[0]["continuations"], [item["quote"] for item in refs[1:]])

    def test_positive_package_can_use_its_own_named_definition(self):
        for definition in ("Риск ДТП входит в пакет", "ДТП покрывается"):
            with self.subTest(definition=definition):
                result, _ = self.check_case("2. Выбран пакет «Город».", f"7. Пакет «Город» — {definition}.")
                self.assertEqual(result["status"], "decided", result)
                self.assertEqual(len(result["verdict"]["citations"]), 2)

    def test_no_extension_to_neighbouring_number_or_other_event(self):
        result, model = self.check_case(facts="Град повредил крышу.", event="hail")
        self.assertIsNone(result["verdict"])
        self.assertFalse(any(c["kind"] == "coverage" for c in model.clauses))
        for selection, rules in [
            (SELECTION, RULES.replace("6.1.3.", "6.1.31.")),
            (SELECTION, RULES.replace("«Повреждение»", "«Другое»")),
            (SELECTION, RULES + "\n6.1.3. Пожара."),
            (SELECTION.replace("п.6.1.3", "пп.6.1.3–6.1.30"), RULES),
            (SELECTION.replace("заключён", "не заключён"), RULES),
            ("2. Страховые риски – «Повреждение».", RULES),
        ]:
            with self.subTest(selection=selection, rules=rules):
                result, _ = self.check_case(selection, rules)
                self.assertEqual(result["status"], "insufficient_evidence", result)

    def test_name_alone_does_not_activate_optional_or_disabled_package(self):
        definition = "7. Пакет «Город» включает ДТП."
        for selection, rules in [
            ("2. Пакет «Город» не выбран.", definition),
            ("2. Если выбран пакет «Город».", definition),
            ("2. Выбран пакет «Город плюс».", definition),
            ("2. Выбран пакет «Город».\n3. Пакет «Город» отключён.", definition),
            ("2. Выбран пакет «Город».", definition + "\n8. Пакет «Город» включает только пожар."),
            ("2. Выбран пакет «Город».", "7. Риск «Город» включает ДТП."),
            ("2. Выбран пакет «Город».", "7. Пакет «Город» включает пожар. При ДТП сообщите в полицию."),
            ("2. Выбран пакет «Город».\n3. ДТП не входит в пакет.", definition),
            ("2. Выбран пакет «Город».", definition + " Франшиза рассчитывается по таблице."),
            ("2. Выбран пакет «Город».", definition[:-1] + " только при выборе дополнительной опции."),
        ]:
            with self.subTest(selection=selection, rules=rules):
                result, _ = self.check_case(selection, rules)
                self.assertEqual(result["status"], "insufficient_evidence", result)

    def test_limitations_in_heading_or_after_selection_are_binding(self):
        for selection, rules in [
            (SELECTION, RULES.replace("повреждение машины", "не покрывает повреждение машины")),
            (SELECTION, RULES.replace("повреждение машины", "исключение из страхования машины")),
            (SELECTION + " Только при подключении дополнительной опции.", RULES),
            (SELECTION + " Текст." * 170 + " Только при подключении дополнительной опции.", RULES),
            (SELECTION + "\n3. Риск «Повреждение» не включён в договор.", RULES),
            (SELECTION + "\n3. ДТП не покрывается по данному пакету.", RULES),
            (SELECTION + "\n3. Лимит выплаты определяется отдельно.", RULES),
            (SELECTION + " Срок действия полиса до __.__.____. ДТП.", RULES),
            (SELECTION, RULES.replace("ДТП)", "ДТП) при выборе опции")),
            (SELECTION, RULES + "\n6.1. «Другой риск» — повреждение при падении дерева."),
        ]:
            with self.subTest(selection=selection[-60:], rules=rules):
                result, _ = self.check_case(selection, rules)
                self.assertEqual(result["status"], "insufficient_evidence", result)

    def test_reference_line_is_not_a_second_definition(self):
        selection = SELECTION + "\n3. Положения об уменьшении ущерба не применяются."
        result, _ = self.check_case(selection, RULES + "\nп.6.1 настоящих Правил страхования.")
        self.assertEqual(result["status"], "decided", result)
        self.assertEqual(len(result["verdict"]["citations"]), 3)

    def test_no_link_or_bad_review_cannot_authorize_payment(self):
        for options in ({"policy_only": True}, {"approved": False}):
            with self.subTest(options=options):
                result, _ = self.check_case(**options)
                self.assertEqual(result["status"], "insufficient_evidence", result)

    def test_exclusion_still_blocks_payment(self):
        selection = SELECTION + "\n3. ДТП не покрывается при обоюдной вине."
        unknown, _ = self.check_case(selection, exclusion="unknown")
        self.assertIn("обоюдн", unknown["question"])
        denied, _ = self.check_case(selection, exclusion="confirmed", facts="ДТП при обоюдной вине.")
        self.assertEqual(denied["verdict"]["outcome"], "denied")
        self.assertEqual(denied["verdict"]["source"]["clause_number"], "3")

    def test_basis_does_not_replace_a_pending_exclusion_citation(self):
        result, _ = self.check_case(SELECTION, RULES + "\n7. ДТП не покрывается на закрытой территории.",
                                    exclusion="unknown")
        self.assertIsNone(result["verdict"])
        self.assertNotIn("question", result)
        self.assertEqual([c["source"]["clause_number"] for c in result["citations"]], ["7", "2", "6.1", "6.1.3"])
        self.assertTrue(result["citations"][0]["source"]["pdf_url"])
        self.assertTrue(result["citations"][-1]["source"]["pdf_url"])

    def test_general_terms_are_not_lost_when_linking_the_definition(self):
        for term in ("Срок действия полиса с 01.01.2026 по 31.12.2026.",
                     "Срок действия полиса до __.__.____.",
                     "Безусловная франшиза 10 000 руб.",
                     "Безусловная франшиза – 10 000 (десять тысяч) рублей на каждый страховой случай."):
            with self.subTest(term=term):
                result, _ = self.check_case(SELECTION + "\n3. " + term)
                self.assertEqual(result["status"], "insufficient_evidence", result)
                self.assertIn("6.1.3", [c["source"]["clause_number"] for c in result["citations"]])
                self.assertIn("3", [c["source"]["clause_number"] for c in result["citations"]])
        denied, _ = self.check_case(SELECTION + "\n3. Безусловная франшиза 10 000 руб.",
                                    facts="Попал в ДТП. Ущерб 5000 руб.")
        self.assertEqual(denied["verdict"]["outcome"], "denied")
        self.assertEqual(denied["verdict"]["source"]["clause_number"], "3")
        self.assertIn("2", [c["source"]["clause_number"] for c in denied["verdict"]["citations"]])

    def test_explicit_period_heading_is_cited_even_after_a_general_condition(self):
        result, _ = self.check_case(SELECTION + "\n3. Страхование действует в России."
                                    "\n4. Срок действия полиса до __.__.____.")
        self.assertEqual(result["status"], "insufficient_evidence", result)
        self.assertIn("4", [c["source"]["clause_number"] for c in result["citations"]])
