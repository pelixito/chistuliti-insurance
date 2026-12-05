import base64
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from gigachat.exceptions import AuthenticationError

from policy_analysis.agent.verdict_agent import run_agent
from policy_analysis.analysis import RequestError, analyze, read_uploaded_policy
from policy_analysis.citations import attach_citations
from policy_analysis.conditions import DATE_QUESTION, LOSS_QUESTION
from policy_analysis.retrieval import select_policy_clauses
from test_retrieval import policy_with_pages


class Model:
    def __init__(self, assessments, event_id="hail"):
        self.assessments = assessments
        self.event_id = event_id

    def invoke(self, messages):
        content = messages[-1].content
        if not content.startswith("{"):
            answer = {"event_id": self.event_id}
        elif "required_clause_indices" in (data := json.loads(content)):
            answer = {
                "facts": [
                    {"clause_index": index, "status": self.assessments[index], "fact": "Оценка условия."}
                    for index in data["required_clause_indices"]
                ],
                "reason": "Оценка завершена.",
            }
        else:
            answer = {"status": "decided", "outcome": "payout", "clause_index": 0, "reason": "Покрытие найдено."}
        return SimpleNamespace(content=json.dumps(answer, ensure_ascii=False))


class PolicyAnalysisTests(unittest.TestCase):
    @patch("policy_analysis.analysis.CHECK_CLAIM_PERIOD", True)
    def test_collision_clarification_uses_the_same_claim_and_original_period(self):
        policy = policy_with_pages(
            "Срок и территория 15.12.2026–14.12.2027, Российская Федерация. Покрытие включает хищение.",
            "2.1. Ущерб покрывается при столкновении с другим автомобилем.",
        )
        payload = {"facts": "С машиной что-то случилось, можно проверить по каско?"}
        with patch("policy_analysis.analysis.read_uploaded_policy", return_value=policy):
            first = analyze(payload, lambda: Model([], "unclear"))
            self.assertEqual(first["question"], "Что именно произошло с автомобилем?")
            payload["clarifications"] = [{"question": first["question"],
                                           "answer": "В меня на перекрёстке въехала другая машина."}]
            second = analyze(payload, lambda: Model(["confirmed"], "unsupported"))
            self.assertEqual(second["event_id"], "accident")
            self.assertEqual(second["question"], DATE_QUESTION)
            payload["event_id"] = second["event_id"]
            payload["clarifications"].append({"question": second["question"], "answer": "Это было 20.12.2026."})
            result = analyze(payload, lambda: Model(["confirmed"]))
        self.assertEqual(result["verdict"]["outcome"], "payout")
        self.assertEqual(result["verdict"]["source"]["clause_number"], "2.1")

    def test_negated_collision_is_not_forced_into_accident(self):
        policy = policy_with_pages("2.1. Ущерб покрывается при ДТП.")
        with patch("policy_analysis.analysis.read_uploaded_policy", return_value=policy):
            result = analyze({"facts": "Я не попал в ДТП, причина повреждения неизвестна."}, lambda: Model([], "unclear"))
        self.assertIsNone(result["verdict"])
        self.assertIn("Что именно", result["question"])

    def test_hail_clarification_accepts_whole_thousands_in_a_natural_answer(self):
        policy = policy_with_pages("2.1. Покрывается ущерб от града. Безусловная франшиза 15 000 руб.")
        payload = {"facts": "Машину побило градом.", "event_id": "hail"}
        with patch("policy_analysis.analysis.read_uploaded_policy", return_value=policy):
            first = analyze(payload, lambda: Model(["confirmed"]))
            self.assertEqual(first["question"], LOSS_QUESTION)
            payload["clarifications"] = [{"question": first["question"], "answer": "Ремонт стоит 40 тысяч рублей."}]
            result = analyze(payload, lambda: Model(["confirmed"]))
        self.assertEqual(result["verdict"]["outcome"], "payout")
        self.assertEqual(result["verdict"]["deductible_rub"], 15_000)

    def test_date_reply_resumes_the_pending_case_without_intent_call(self):
        policy = policy_with_pages("1.1. Договор действует с 01.01.2026 по 31.12.2026.",
                                   "2.1. Угон покрывается.")
        payload = {"facts": "Мою машину угнали.", "event_id": "theft", "pending_question": DATE_QUESTION,
                   "message": "Это было 20.12.2026."}
        with patch("policy_analysis.analysis.read_uploaded_policy", return_value=policy):
            result = analyze(payload, lambda: Model(["confirmed"]))
        self.assertEqual(result["verdict"]["outcome"], "payout")
        self.assertEqual(result["case_state"]["input"]["clarifications"],
                         [{"question": DATE_QUESTION, "answer": payload["message"]}])

    def test_new_case_replaces_old_case_facts(self):
        policy = policy_with_pages("2.1. Покрывается ущерб от града.")
        payload = {"facts": "Мою машину угнали.", "event_id": "theft", "pending_question": DATE_QUESTION,
                   "message": "А у меня другой случай: машину побило градом."}
        seen = []
        class CaseModel:
            def invoke(self, messages):
                data = json.loads(messages[-1].content)
                seen.append(data)
                if "required_clause_indices" in data:
                    reply = {"facts": [{"clause_index": 0, "status": "confirmed", "fact": "Град подтверждён."}]}
                else:
                    reply = {"kind": "new_case", "event_id": "hail"}
                return SimpleNamespace(content=json.dumps(reply, ensure_ascii=False))
        with patch("policy_analysis.analysis.read_uploaded_policy", return_value=policy):
            result = analyze(payload, CaseModel)
        self.assertEqual(result["verdict"]["outcome"], "payout")
        self.assertEqual(result["case_state"]["input"], {"facts": payload["message"], "event_id": "hail"})
        self.assertEqual(seen[-1]["facts"], payload["message"])

    def test_isolated_clause_number_starts_its_own_section(self):
        policy = policy_with_pages(
            "2.1. Покрывается ущерб от града при условии",
            "передачи акта осмотра.\n2.2.\nЕстественный износ не покрывается.",
        )
        self.assertEqual(
            [(part.source.page_number, part.source.clause_number) for part in policy.clause_fragments],
            [(1, "2.1"), (2, "2.1"), (2, "2.2")],
        )

    def test_new_paragraph_is_not_mislabeled_as_previous_clause(self):
        policy = policy_with_pages(
            "2.1. Покрывается ущерб от града.",
            "Страхователь обязан уведомить страховщика в течение суток.",
        )
        self.assertIsNone(policy.clause_fragments[-1].source.clause_number)

    def test_retrieves_list_and_general_exclusion(self):
        policy = policy_with_pages(
            "2.1. Покрываемые риски:\n— град;\n— удар молнии.\n"
            "5.1. Страховщик не выплачивает возмещение за повреждения во время соревнований."
        )
        clauses = select_policy_clauses(policy, "hail")
        self.assertEqual([(c["kind"], c["source"]["clause_number"]) for c in clauses], [
            ("coverage", "2.1"), ("exclusion", "5.1"),
        ])

    def test_confirmed_exclusion_determines_result(self):
        policy = policy_with_pages(
            "2.1. Покрывается ущерб от града.\n"
            "3.1. Не возмещаются повреждения во время соревнований."
        )
        clauses = select_policy_clauses(policy, "hail")
        result = run_agent("hail", "Град повредил машину на соревнованиях.", clauses, Model(["confirmed", "confirmed"]))
        self.assertEqual(result["verdict"]["outcome"], "denied")
        self.assertEqual(result["verdict"]["source"]["clause_number"], "3.1")

    def test_unknown_exclusion_requires_clarification(self):
        policy = policy_with_pages(
            "2.1. Покрывается ущерб от града.\n"
            "3.1. Не возмещаются повреждения во время соревнований."
        )
        clauses = select_policy_clauses(policy, "hail")
        result = run_agent("hail", "Град повредил машину.", clauses, Model(["confirmed", "unknown"]), ask_questions=True)
        self.assertEqual(result["status"], "insufficient_evidence")
        self.assertTrue(result["question"])

    def test_unconditional_deductible_boundaries(self):
        policy = policy_with_pages(
            "2.1. Покрывается ущерб от града.",
            "4.1. Безусловная франшиза составляет 15 000 руб.",
        )
        clauses = select_policy_clauses(policy, "hail")
        for amount, expected in [(10_000, "denied"), (15_000, "denied"), (40_000, "payout")]:
            with self.subTest(amount=amount):
                result = run_agent("hail", f"Машину побило градом, ущерб {amount} руб.", clauses, Model(["confirmed"]))
                self.assertEqual(result["verdict"]["outcome"], expected)
                if expected == "denied":
                    self.assertEqual(result["verdict"]["source"]["clause_number"], "4.1")

    def test_deductible_in_the_amount_of_is_applied(self):
        policy = policy_with_pages(
            "2.1. Покрывается ущерб от града.",
            "4.1. Безусловная франшиза в размере 15 000 руб.",
        )
        clauses = select_policy_clauses(policy, "hail")
        result = run_agent("hail", "Град повредил автомобиль. Ущерб 10 000 руб.", clauses, Model(["confirmed"]))
        self.assertEqual(result["verdict"]["outcome"], "denied")
        self.assertEqual(result["verdict"]["deductible_rub"], 15_000)
        self.assertEqual(result["verdict"]["source"]["clause_number"], "4.1")

    def test_period_checks_known_date_and_asks_for_missing_date(self):
        policy = policy_with_pages(
            "1.1. Договор действует с 01.01.2026 по 31.12.2026.",
            "2.1. Покрывается ущерб от града.",
        )
        clauses = select_policy_clauses(policy, "hail")
        outside = run_agent("hail", "Град повредил машину. Дата события 01.01.2027.", clauses, Model(["confirmed"]))
        self.assertEqual(outside["verdict"]["outcome"], "denied")
        self.assertEqual(outside["verdict"]["source"]["page"], 1)
        outside = attach_citations({"clauses": clauses}, outside)
        self.assertEqual(outside["verdict"]["citations"][0]["source"]["clause_number"], "1.1")
        unknown = run_agent("hail", "Град повредил машину.", clauses, Model(["confirmed"]), ask_questions=True)
        self.assertEqual(unknown["status"], "insufficient_evidence")
        self.assertIn("дата", unknown["question"].lower())

    def test_rules_without_an_individual_policy_cannot_decide_a_claim(self):
        rules = policy_with_pages(
            "",
            "УТВЕРЖДЕНЫ\nПРАВИЛА\nСТРАХОВАНИЯ СРЕДСТВ НАЗЕМНОГО ТРАНСПОРТА",
            "2.1. Угон не покрывается, если водитель оставил ключи в машине.",
        )
        with patch("policy_analysis.analysis.read_uploaded_policy", return_value=rules):
            result = analyze({"facts": "Машину угнали с ключами внутри."}, lambda: Model(["confirmed"], "theft"))
        self.assertEqual(result["status"], "insufficient_evidence")
        self.assertEqual(result["event_id"], "theft")
        self.assertIsNone(result["verdict"])
        self.assertIn("полис", result["message"].casefold())

    def test_invalid_gigachat_credentials_are_reported_separately(self):
        policy = policy_with_pages("2.1. Угон покрывается.")

        class UnauthorizedModel:
            def invoke(self, messages):
                raise AuthenticationError("https://example.test/", 401, None, None)

        with patch("policy_analysis.analysis.read_uploaded_policy", return_value=policy):
            for payload in ({"facts": "Машину угнали."}, {"facts": "Машину угнали.", "event_id": "theft"}):
                with self.subTest(payload=payload):
                    with self.assertRaises(RequestError) as error:
                        analyze(payload, UnauthorizedModel)
                    self.assertEqual(error.exception.status, 503)
                    self.assertIn("GIGACHAT_CREDENTIALS", str(error.exception))

    def test_missing_or_wrong_rules_prevent_verdict(self):
        policy = policy_with_pages("1. Применяются правила редакции 1.\n2. Угон покрывается.")
        different_rules = policy_with_pages("ПРАВИЛА КАСКО\nРедакция 2")
        payload = {"facts": "Автомобиль угнали.", "event_id": "theft"}
        for rules in [None, different_rules]:
            with self.subTest(rules=rules):
                request = {**payload, **({"rules_document": {}} if rules else {})}
                with patch("policy_analysis.analysis.read_uploaded_policy", side_effect=[policy, rules]):
                    result = analyze(request, lambda: Model(["confirmed"]))
                self.assertEqual(result["status"], "insufficient_evidence")
                self.assertIsNone(result["verdict"])

    def test_same_edition_from_another_insurer_or_product_is_rejected(self):
        policy = policy_with_pages(
            "1. Применяются правила КАСКО АО «Страховщик А» редакции 1.\n2. Угон покрывается."
        )
        for header in ('ПРАВИЛА КАСКО АО «Страховщик Б»', 'ПРАВИЛА ДМС АО «Страховщик А»'):
            with self.subTest(header=header):
                rules = policy_with_pages(header + "\nРедакция 1\n12.1. Угон не покрывается.")
                with patch("policy_analysis.analysis.read_uploaded_policy", side_effect=[policy, rules]):
                    result = analyze({"facts": "Автомобиль угнали.", "event_id": "theft", "rules_document": {}},
                                     lambda: Model(["confirmed", "confirmed"]))
                self.assertEqual(result["status"], "insufficient_evidence")
                self.assertTrue(result["requires_rules"])
                self.assertIsNone(result["verdict"])

    def test_matching_rules_are_considered_and_cited(self):
        policy = policy_with_pages("1. Применяются правила КАСКО АО «Страховщик А» редакции 1.\n2. Угон покрывается.")
        rules = policy_with_pages(
            "ПРАВИЛА КАСКО АО «Страховщик А»\nРедакция 1\n"
            "12.1. Угон не покрывается, если страховщику не переданы оба комплекта ключей."
        )
        with patch("policy_analysis.analysis.read_uploaded_policy", side_effect=[policy, rules]):
            result = analyze({
                "facts": "Автомобиль угнали. Страховщику не переданы оба комплекта ключей.",
                "event_id": "theft",
                "rules_document": {},
            }, lambda: Model(["confirmed", "confirmed"]))
        self.assertEqual(result["verdict"]["outcome"], "denied")
        source = result["verdict"]["citations"][0]["source"]
        self.assertEqual((source["document_kind"], source["clause_number"]), ("rules", "12.1"))

    def test_general_deductible_in_matching_rules_applies_to_policy_coverage(self):
        rules = policy_with_pages(
            'ПРАВИЛА КАСКО АО «Страховщик А»\nРедакция 1\n3.1. Безусловная франшиза 15 000 руб.'
        )
        cases = (
            ("", "confirmed", "denied", "rules", "3.1"),
            ("", "refuted", "denied", "rules", "3.1"),
            (" Безусловная франшиза 5 000 руб.", "confirmed", "payout", "policy", "2.1"),
            (" Без франшизы.", "confirmed", "payout", "policy", "2.1"),
            ("\n4.1. Франшиза не применяется.", "confirmed", "payout", "policy", "2.1"),
            ("\n4.1. Пункт 3.1 Правил не применяется.", "confirmed", "payout", "policy", "2.1"),
        )
        for condition, assessment, outcome, document, number in cases:
            with self.subTest(condition=condition, assessment=assessment):
                policy = policy_with_pages(
                    '1.1. Применяются правила КАСКО АО «Страховщик А» редакции 1.\n'
                    "2.1. Покрывается ущерб от града." + condition
                )
                with patch("policy_analysis.analysis.read_uploaded_policy", side_effect=[policy, rules]):
                    result = analyze({"facts": "Машину побило градом. Ущерб 10 000 руб.",
                                      "event_id": "hail", "rules_document": {}},
                                     lambda: Model([assessment]))
                self.assertEqual(result["rules_origin"], "attachment")
                verdict = result["verdict"]
                self.assertEqual(verdict["outcome"], outcome)
                self.assertEqual((verdict["source"]["document_kind"], verdict["source"]["clause_number"]),
                                 (document, number))
                if document == "rules":
                    self.assertIn(verdict["quote"], rules.pages[0].text)

    def test_exclusion_for_all_risks_applies_to_hail_when_it_mentions_accidents(self):
        policy = policy_with_pages(
            "2.1. Покрывается ущерб от града.",
            "3.1. Для всех страховых рисков, в том числе ДТП, ущерб во время автогонки не покрывается.",
        )
        with patch("policy_analysis.analysis.read_uploaded_policy", return_value=policy):
            result = analyze({"event_id": "hail", "facts": "Во время автогонки машину повредил град."},
                             lambda: Model(["confirmed", "confirmed"]))
        self.assertEqual(result["verdict"]["outcome"], "denied")
        self.assertEqual(result["verdict"]["source"]["page"], 2)
        self.assertIn(result["verdict"]["quote"], policy.pages[1].text)

    @patch("policy_analysis.analysis.CHECK_CLAIM_PERIOD", True)
    def test_contract_period_beside_theft_coverage_applies_to_hail(self):
        policy = policy_with_pages(
            "1.1. Договор действует с 01.01.2026 по 30.06.2026 включительно. Угон автомобиля покрывается.",
            "2.1. Покрывается ущерб от града.",
        )
        for assessment in ("confirmed", "refuted"):
            with self.subTest(assessment=assessment):
                with patch("policy_analysis.analysis.read_uploaded_policy", return_value=policy):
                    result = analyze({"event_id": "hail", "facts": "Машину побило градом. Дата события 01.07.2026."},
                                     lambda: Model([assessment]))
                self.assertEqual(result["verdict"]["outcome"], "denied")
                self.assertEqual(result["verdict"]["source"]["clause_number"], "1.1")
                self.assertIn(result["verdict"]["quote"], policy.pages[0].text)

    def test_registry_rules_are_consulted_after_an_explicit_reference(self):
        policy = policy_with_pages("Применяются правила КАСКО АО «Страховщик А» редакции 1.\n2. Угон покрывается.")
        rules = policy_with_pages("12.1. Угон не покрывается, если не переданы ключи.")
        with patch("policy_analysis.analysis.read_uploaded_policy", return_value=policy), \
             patch("policy_analysis.analysis.find_registered_rules", return_value=rules) as lookup:
            result = analyze({"event_id": "theft", "facts": "Машину угнали, ключи страховщику не переданы."},
                             lambda: Model(["confirmed", "confirmed"]))
        lookup.assert_called_once()
        self.assertEqual(result["rules_origin"], "registry")
        self.assertEqual(result["verdict"]["outcome"], "denied")
        self.assertEqual(result["verdict"]["source"]["document_kind"], "rules")

    def test_explicit_contract_exception_overrides_the_numbered_rule(self):
        policy = policy_with_pages("Применяются правила КАСКО АО «Страховщик А» редакции 1.\n"
                                   "2. Угон покрывается.\n3. Пункт 12.1 Правил не применяется.")
        rules = policy_with_pages("12.1. Угон не покрывается, если не переданы ключи.")
        with patch("policy_analysis.analysis.read_uploaded_policy", return_value=policy), \
             patch("policy_analysis.analysis.find_registered_rules", return_value=rules):
            result = analyze({"event_id": "theft", "facts": "Машину угнали, ключи страховщику не переданы."},
                             lambda: Model(["confirmed"]))
        self.assertEqual(result["verdict"]["outcome"], "payout")
        sources = [citation["source"]["clause_number"] for citation in result["verdict"]["citations"]]
        self.assertIn("3", sources)

    def test_direct_opposite_rule_yields_to_the_contract(self):
        policy = policy_with_pages("Применяются правила КАСКО АО «Страховщик А» редакции 1.\n2. Угон покрывается.")
        rules = policy_with_pages("12.1. Угон не покрывается.")
        with patch("policy_analysis.analysis.read_uploaded_policy", return_value=policy), \
             patch("policy_analysis.analysis.find_registered_rules", return_value=rules):
            result = analyze({"event_id": "theft", "facts": "Машину угнали."}, lambda: Model(["confirmed"]))
        self.assertEqual(result["verdict"]["outcome"], "payout")
        self.assertEqual(result["verdict"]["source"]["document_kind"], "policy")

    @patch("policy_analysis.analysis.CHECK_CLAIM_PERIOD", True)
    def test_analysis_uses_date_and_amount_from_separate_clarifications(self):
        policy = policy_with_pages(
            "1.1. Договор действует с 01.01.2026 по 31.12.2026.",
            "2.1. Покрывается ущерб от града.",
            "4.1. Безусловная франшиза составляет 15 000 руб.",
        )
        request = {
            "facts": "Машину побило градом.",
            "filename": "policy.pdf",
            "pdf_base64": base64.b64encode(b"fixture").decode(),
            "clarifications": [
                {"question": DATE_QUESTION, "answer": "31.12.2026"},
                {"question": LOSS_QUESTION, "answer": "40 000"},
            ],
        }
        with patch("policy_analysis.analysis.read_policy_pdf_bytes", return_value=policy) as parse:
            result = analyze(request, lambda: Model(["confirmed"]))
        parse.assert_called_once_with(b"fixture", "policy.pdf")
        self.assertEqual(result["verdict"]["outcome"], "payout")
        self.assertEqual({citation["source"]["page"] for citation in result["verdict"]["citations"]}, {1, 2, 3})

    def test_claim_skips_policy_period_and_still_checks_deductible(self):
        separate_period = "1.1. Договор действует с 01.01.2026 по 31.12.2026."
        coverage = "2.1. Покрывается ущерб от града."
        deductible = "3.1. Безусловная франшиза 15 000 руб."
        for pages in ((separate_period, coverage, deductible),
                      (coverage + " " + separate_period.removeprefix("1.1. ") + " " + deductible.removeprefix("3.1. "),)):
            policy = policy_with_pages(*pages)
            for facts, outcome in (
                ("Машину побило градом. Ущерб 20 000 руб.", "payout"),
                ("Машину побило градом. Дата события 01.01.2027. Ущерб 20 000 руб.", "payout"),
                ("Машину побило градом. Дата события 01.01.2027. Ущерб 10 000 руб.", "denied"),
            ):
                with self.subTest(pages=pages, facts=facts):
                    model = Model(["confirmed"])
                    with patch("policy_analysis.analysis.read_uploaded_policy", return_value=policy), \
                         patch.object(model, "invoke", wraps=model.invoke) as model_call:
                        result = analyze({"facts": facts, "event_id": "hail"}, lambda: model)
                    model_input = json.loads(model_call.call_args.args[0][-1].content)
                    self.assertNotIn("31.12.2026", json.dumps(model_input["clauses"]))
                    self.assertEqual(result["verdict"]["outcome"], outcome)
                    self.assertIsNone(result.get("question"))
                    self.assertIn(result["verdict"]["quote"], pages[result["verdict"]["source"]["page"] - 1])

    def test_no_claim_verdict_when_event_remains_unclear(self):
        policy = policy_with_pages("2.1. Покрывается ущерб от града.")
        with patch("policy_analysis.analysis.read_uploaded_policy", return_value=policy):
            result = analyze({"facts": "Повреждён автомобиль."}, lambda: Model([], "unclear"))
        self.assertEqual(result["status"], "insufficient_evidence")
        self.assertTrue(result["question"])

    def test_non_pdf_attachment_is_rejected(self):
        for invalid in [[], {"filename": "rules.txt", "pdf_base64": ""}, {"filename": "rules.pdf", "pdf_base64": "!!!"}]:
            with self.subTest(invalid=invalid), self.assertRaises(RequestError) as error:
                read_uploaded_policy(invalid)
            self.assertEqual(error.exception.status, 400)
