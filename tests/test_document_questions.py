import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from policy_analysis.analysis import analyze
from policy_analysis.document_questions import _ranked_fragments
from test_retrieval import policy_with_pages


class DocumentModel:
    def __init__(self, answer, event_id="document_question", search_query=None):
        self.answer = answer
        self.event_id = event_id
        self.search_query = search_query
        self.calls = []

    def invoke(self, messages):
        self.calls.append(messages)
        if len(self.calls) == 1:
            data = {"event_id": self.event_id, "search_query": self.search_query}
        elif "черновик" in messages[0].content:
            data = {"approved": True}
        else:
            data = self.answer(json.loads(messages[-1].content))
        return SimpleNamespace(content=json.dumps(data, ensure_ascii=False))


class DocumentQuestionsTests(unittest.TestCase):
    def setUp(self):
        self.policy = policy_with_pages(
            "2.2. Страховщик выплачивает возмещение в течение 10 рабочих дней после получения "
            "и составления всех необходимых документов.",
            "2.14. Страховщик освобождается от выплаты, если страхователь умышленно не принял мер для уменьшения ущерба.\n"
            "2.16. Страховщик освобождается от выплаты, если выгодоприобретатель реализовал право требования к страхователю.",
            "4.6. В случаях, не предусмотренных договором, применяется закон и правила страхования.\n"
            "5.4. Страховщик вправе изменить условия в соответствии с Правилами страхования.",
        )

    def send(self, question, model):
        with patch("policy_analysis.analysis.read_uploaded_policy", return_value=self.policy):
            return analyze({"facts": question}, lambda: model)

    def test_off_topic_request_stops_before_pdf_and_generation(self):
        for mode in ("general", None):
            model = DocumentModel(lambda _: self.fail("Генерация вне темы"), "out_of_scope")
            with patch("policy_analysis.analysis.read_uploaded_policy") as read_pdf:
                result = analyze({"mode": mode, "facts": "Напиши анекдот про страховую."}, lambda: model)
            read_pdf.assert_not_called()
            self.assertEqual(result["status"], "out_of_scope")
            self.assertEqual(len(model.calls), 1)

    def test_general_chat_accepts_question_without_pdf(self):
        replies = iter(['{"event_id":"general_question"}', "ОСАГО покрывает ответственность водителя.", '{"approved":true}'])
        model = SimpleNamespace(invoke=lambda messages: SimpleNamespace(content=next(replies)))
        with patch("policy_analysis.analysis.read_uploaded_policy") as read_pdf:
            result = analyze({"mode": "general", "facts": "Как застраховать машину?"}, lambda: model)
        read_pdf.assert_not_called()
        self.assertEqual(result["status"], "answered")
        self.assertIn("ОСАГО", result["message"])

    def test_general_insurance_does_not_send_policy_passages(self):
        for question in ("Как работает страховая?", "Как мне застраховать машину?"):
            model = DocumentModel(lambda _: None, "general_question")
            classify = model.invoke

            def invoke(messages):
                if not model.calls:
                    return classify(messages)
                if "черновик" in messages[0].content:
                    return SimpleNamespace(content='{"approved":true}')
                self.assertEqual(messages[-1].content, question)
                return SimpleNamespace(content="Сначала определите нужное покрытие.")

            model.invoke = invoke
            result = analyze({"facts": question, "mode": "general"}, lambda: model)
            self.assertEqual(result["status"], "answered")
            self.assertTrue(result["message"].startswith("Общая справка"))
            self.assertNotIn("citations", result)

    def test_general_label_in_policy_chat_still_uses_document(self):
        def answer(data):
            passage = next(p for p in data["passages"] if p["clause_number"] == "2.2")
            return {"status": "answered", "answer": "Срок выплаты — 10 рабочих дней.",
                    "citations": [{"index": passage["index"], "quote": "в течение 10 рабочих дней"}]}

        for label in ("general_question", "ambiguous_topic"):
            with self.subTest(label=label):
                result = self.send("А долго ждать выплаты?", DocumentModel(answer, label))
                self.assertEqual(result["status"], "answered")
                self.assertEqual(result["citations"][0]["source"]["clause_number"], "2.2")

    def test_case_can_return_grounded_explanation_and_clarification(self):
        def answer(data):
            self.assertEqual(data["mode"], "case")
            passage = next(p for p in data["passages"] if p["clause_number"] == "2.2")
            return {"status": "answered", "answer": "Срок применяется при страховом случае.",
                    "question": "При каких работах пострадала вещь?",
                    "citations": [{"index": passage["index"], "quote": "в течение 10 рабочих дней"}]}

        result = self.send("Повредили вещь клиента. Будет ли выплата?", DocumentModel(answer, "unsupported"))
        self.assertEqual(result["question"], "При каких работах пострадала вещь?")
        self.assertIsNone(result["verdict"])
        self.assertTrue(result["citations"])

    def test_scenario_set_preserves_grounded_examples_when_a_group_is_short(self):
        def run(count):
            def invoke(messages):
                if "черновик" in messages[0].content:
                    return SimpleNamespace(content='{"approved":true}')
                passages = json.loads(messages[-1].content)["passages"]
                passage = next(p for p in passages if p["clause_number"] == "2.2")
                response = {
                    group: [{"text": f"{group} {i}", "index": passage["index"]} for i in range(size)]
                    for group, size in (("covered", 5), ("excluded", count))
                }
                return SimpleNamespace(content=json.dumps(response))

            with patch("policy_analysis.analysis.read_uploaded_policy", return_value=self.policy):
                return analyze({"mode": "scenario_set", "facts": "Симуляция"},
                               lambda: SimpleNamespace(invoke=invoke))

        answer = run(5)
        self.assertEqual(answer["status"], "answered")
        self.assertEqual(answer["message"].count("[Источник 1]"), 10)
        partial = run(4)
        self.assertEqual(partial["status"], "answered")
        self.assertEqual(partial["message"].count("[Источник 1]"), 9)
        self.assertIn("без покрытия — 4 из 5", partial["message"])

    def test_simulation_rejects_mismatched_clause_number(self):
        def answer(data):
            self.assertEqual(data["mode"], "simulation")
            passage = next(p for p in data["passages"] if p["clause_number"] == "2.2")
            return {"status": "answered", "answer": "В примере срок указан в п. 2.7.",
                    "citations": [{"index": passage["index"], "quote": "в течение 10 рабочих дней"}]}

        result = self.send("Придумай пример о сроке выплаты.", DocumentModel(answer, "simulation"))
        self.assertEqual(result["status"], "insufficient_evidence")

    def test_deadline_is_answered_from_pdf_without_rule_edition(self):
        def answer(data):
            passage = next(p for p in data["passages"] if p["clause_number"] == "2.2")
            return {"status": "answered", "answer": "В течение 10 рабочих дней после подготовки всех документов.",
                    "citations": [{"index": passage["index"], "quote": "в течение 10 рабочих дней"}]}

        model = DocumentModel(answer)
        result = self.send("в течении скольки рабочих дней страховщик должен выплатить", model)
        self.assertEqual(result["status"], "answered")
        self.assertIn("10 рабочих дней", result["message"])
        self.assertIsNone(result["verdict"])
        self.assertEqual(result["citations"][0]["source"]["page"], 1)
        self.assertEqual(result["citations"][0]["source"]["clause_number"], "2.2")
        self.assertEqual(len(model.calls), 3)

    def test_release_from_payment_may_cite_multiple_clauses(self):
        def answer(data):
            passages = [p for p in data["passages"] if p["clause_number"] in ("2.14", "2.16")]
            return {"status": "answered", "answer": "Есть два основания.",
                    "citations": [{"index": p["index"], "quote": p["text"]} for p in passages]}

        result = self.send("когда страховщик освобождается от выплаты", DocumentModel(answer))
        self.assertEqual(result["status"], "answered")
        self.assertEqual({source["source"]["clause_number"] for source in result["citations"]}, {"2.14", "2.16"})
        self.assertTrue(all(source["source"]["page"] == 2 for source in result["citations"]))

    def test_fabricated_quote_is_rejected(self):
        model = DocumentModel(lambda data: {"status": "answered", "answer": "90 дней", "citations": [
            {"index": data["passages"][0]["index"], "quote": "в течение 90 рабочих дней"},
        ]})
        result = self.send("Какой срок выплаты?", model)
        self.assertEqual(result["status"], "insufficient_evidence")
        self.assertNotIn("90", result["message"])

    def test_exact_quote_recovers_its_source_when_the_model_uses_the_wrong_index(self):
        model = DocumentModel(lambda data: {"status": "answered", "answer": "Срок составляет 10 рабочих дней.",
                                            "citations": [{"index": 999, "quote": "в течение 10 рабочих дней"}]})
        result = self.send("Какой срок выплаты?", model)
        self.assertEqual(result["status"], "answered")
        self.assertEqual(result["citations"][0]["source"]["clause_number"], "2.2")

    def test_wrong_index_cannot_be_recovered_from_an_ambiguous_quote(self):
        self.policy = policy_with_pages(
            "2.2. Страховщик выплачивает возмещение в течение 10 рабочих дней.",
            "3.1. Страхователь предоставляет документы в течение 10 рабочих дней.",
        )
        model = DocumentModel(lambda data: {"status": "answered", "answer": "Срок составляет 10 рабочих дней.",
                                            "citations": [{"index": 999, "quote": "в течение 10 рабочих дней"}]})
        result = self.send("Какой срок выплаты?", model)
        self.assertEqual(result["status"], "insufficient_evidence")

    def test_list_marker_variants_preserve_the_original_quote(self):
        self.policy = policy_with_pages(
            "3.1. Выгодоприобретатель представляет:\n"
            "а) заявление о выплате;\nб) документ, удостоверяющий личность;\nв) подтверждение страхового случая."
        )
        model = DocumentModel(lambda data: {"status": "answered", "answer": "Заявление, удостоверение личности и подтверждение.", "citations": [
            {"index": data["passages"][0]["index"],
             "quote": "Выгодоприобретатель представляет:\na) заявление о выплате;\nb) документ, удостоверяющий личность;\nc) подтверждение страхового случая."},
        ]})
        result = self.send("Какие документы нужны для выплаты?", model)
        self.assertEqual(result["status"], "answered")
        quote, = result["citations"]
        self.assertIn("а) заявление", quote["quote"])
        self.assertIn("б) документ", quote["quote"])

    def test_claim_still_checks_linked_rules(self):
        model = DocumentModel(None, "theft")
        result = self.send("Автомобиль угнали, выплатят ли мне?", model)
        self.assertEqual(result["status"], "insufficient_evidence")
        self.assertIn("редакцию", result["message"])
        self.assertEqual(len(model.calls), 1)

    def test_colloquial_question_gets_pdf_answer_even_if_routed_as_unsupported(self):
        self.policy = policy_with_pages(
            "4.2. За просрочку выплаты страхового возмещения начисляется пеня 0,05 % за каждый день просрочки."
        )

        def answer(data):
            passage = data["passages"][0]
            return {"status": "answered", "answer": "Пеня 0,05 % за день.",
                    "citations": [{"index": passage["index"], "quote": passage["text"]}]}

        for event_id in ("unsupported", "unclear"):
            with self.subTest(event_id=event_id):
                result = self.send("что будет если просрочить выплату", DocumentModel(answer, event_id))
                self.assertEqual(result["status"], "answered")
                self.assertEqual(result["citations"][0]["source"]["clause_number"], "4.2")

    def test_unsupported_claim_without_a_document_answer_stays_unsupported(self):
        model = DocumentModel(lambda data: {"status": "insufficient_evidence"}, "unsupported")
        result = self.send("У меня вчера сгорела машина. Будет ли выплата?", model)
        self.assertIn("вида события", result["message"])
        self.assertEqual(len(model.calls), 2)

    def test_expanded_search_query_locates_clause_without_rewording_question(self):
        self.policy = policy_with_pages(
            "4.2. Пеня за просрочку выплаты страхового возмещения составляет 0,05 процента за день.\n"
            + "\n".join(f"6.{i}. Страховая заплатит позже срока внесения дополнительного взноса." for i in range(1, 26))
        )
        question = "а если страховая заплатит позже срока"

        def answer(data):
            self.assertEqual(data["question"], question)
            passage = next(p for p in data["passages"] if p["clause_number"] == "4.2")
            return {"status": "answered", "answer": "Договор предусматривает пеню.",
                    "citations": [{"index": passage["index"], "quote": passage["text"]}]}

        result = self.send(question, DocumentModel(answer, search_query="пеня просрочка выплаты страхового возмещения"))
        self.assertEqual(result["status"], "answered")

    def test_missing_answer_does_not_invent_external_rules(self):
        model = DocumentModel(lambda data: {"status": "insufficient_evidence", "answer": None, "citations": []})
        result = self.send("Какой перечень рисков в неназванных Правилах страхования?", model)
        self.assertEqual(result["status"], "insufficient_evidence")
        self.assertIn("в загруженном договоре", result["message"].lower())

    def test_application_checklist_keeps_its_clause_number(self):
        policy = policy_with_pages(
            "3.1. При наступлении страхового случая,\n"
            "Выгодоприобретателем представляется:\n"
            "а) заявление о выплате;\nб) документ, удостоверяющий личность.\n"
            "3.2. Наследники представляют свои документы."
        )
        self.assertIn("б) документ", policy.clause_fragments[0].text)
        self.assertEqual(policy.clause_fragments[0].source.clause_number, "3.1")

    def test_questions_find_contract_terms_with_different_wording(self):
        policy = policy_with_pages(
            "1.1. Страховщик возмещает вред жизни, здоровью или имуществу третьих лиц в пределах 1 000 000 рублей.\n"
            "1.2. Объектом страхования являются имущественные интересы страхователя.\n"
            "3.1. К заявлению о выплате прилагаются паспорт и подтверждающие сведения.\n"
            "3.2. При обращении наследников предъявляется свидетельство о смерти.\n"
            "3.3. Выгодоприобретатель предоставляет страховой полис.\n"
            + "\n".join(f"6.{i}. В этом документе правила возмещения ущерба изложены в другом документе."
                        for i in range(1, 26))
        )
        for question, clauses in [
            ("что застраховано в этом докуметне", {"1.1", "1.2"}),
            ("какие документы необходимо заполнить для возмещения ущерба", {"3.1", "3.2", "3.3"}),
        ]:
            with self.subTest(question=question):
                passages = _ranked_fragments(policy, question)
                self.assertTrue(clauses <= {p.source.clause_number for p in passages.values()})

class ScenarioFollowupTests(unittest.TestCase):
    def setUp(self):
        self.policy = policy_with_pages("1. Ущерб от града покрывается страхованием.")

    def test_scoped_examples_exclude_history_and_other_group(self):
        previous = "Град повредил капот автомобиля на парковке."
        new = "Град разбил заднее стекло машины возле дома."

        def invoke(messages):
            data = json.loads(messages[-1].content)
            if "черновик" in messages[0].content:
                self.assertIn(previous, str(data))
                return SimpleNamespace(content='{"approved":true}')
            self.assertEqual(data["scenario_kind"], "covered")
            self.assertEqual(data["previous_scenarios"], [previous])
            index = data["passages"][0]["index"]
            result = {"covered": [
                {"text": "На парковке град повредил капот автомобиля!", "index": index},
                {"text": new, "index": index},
                {"text": "Нет источника", "index": -1},
            ], "excluded": [{"text": "Другая группа", "index": index}]}
            return SimpleNamespace(content=json.dumps(result))

        with patch("policy_analysis.analysis.read_uploaded_policy", return_value=self.policy):
            result = analyze({"mode": "scenario_set", "scenario_kind": "covered", "previous_scenarios": [previous]},
                             lambda: SimpleNamespace(invoke=invoke))
        self.assertEqual(result["scenario_examples"], [new])
        self.assertIn("1 из 5", result["message"])
        self.assertIn("[Источник 1]", result["message"])
        self.assertNotIn("Нестраховые случаи", result["message"])

    def test_invalid_scenario_options_fail_before_pdf(self):
        for fields in ({"scenario_kind": []}, {"scenario_kind": None}, {"scenario_kind": "both"},
                       {"previous_scenarios": "строка"}, {"previous_scenarios": [" "]},
                       {"previous_scenarios": [123]}, {"previous_scenarios": ["x" * 1201]}):
            with self.subTest(fields=fields):
                with patch("policy_analysis.analysis.read_uploaded_policy") as read_pdf:
                    with self.assertRaisesRegex(ValueError, "пример"):
                        analyze({"mode": "scenario_set", "facts": "Симуляция", **fields}, lambda: None)
                read_pdf.assert_not_called()


class ExclusionOverviewTests(unittest.TestCase):
    def overview(self, document, rules=None):
        def no_model():
            self.fail("Перечень явных исключений должен работать без модели.")

        with (patch("policy_analysis.analysis.read_uploaded_policy", return_value=document),
              patch("policy_analysis.analysis.read_linked_rules", return_value=rules)):
            return analyze({"facts": "Какие есть исключения?"}, no_model)

    def test_reads_explicit_exclusions_and_groups_approved_rules_separately(self):
        policy = policy_with_pages("1. Ущерб от гонок не подлежит возмещению.")
        rules = policy_with_pages("2. Естественный износ не является страховым случаем.")
        answer = self.overview(policy, rules)
        self.assertEqual(answer["status"], "answered")
        self.assertIsNone(answer["verdict"])
        self.assertIn("В полисе", answer["message"])
        self.assertIn("В связанных правилах", answer["message"])
        self.assertEqual(answer["exclusion_sources"], [[0], [1]])
        self.assertEqual([c["source"]["document_kind"] for c in answer["citations"]], ["policy", "rules"])
        self.assertEqual([c["quote"] for c in answer["citations"]],
                         ["Ущерб от гонок не подлежит возмещению.",
                          "Естественный износ не является страховым случаем."])

    def test_rules_pdf_is_explained_as_general_rules(self):
        policy = policy_with_pages("ПРАВИЛА СТРАХОВАНИЯ", "2. Ущерб от гонок не покрывается.")
        with patch("policy_analysis.analysis.is_rules_document", return_value=True):
            answer = self.overview(policy)
        self.assertIn("В загруженных правилах", answer["message"])
        self.assertNotIn("В полисе", answer["message"])
        self.assertEqual(answer["citations"][0]["source"]["page"], 2)

    def test_payment_restrictions_preserve_conditions_and_references(self):
        policy = policy_with_pages("Договор страхования",
            "2.12. Нарушение обязанности, предусмотренной п. 2.11, дает Страховщику право отказать "
            "в выплате части возмещения, если он не мог уменьшить убытки.\n"
            "2.14. Страховщик освобождается от выплаты частично, если не приняты меры, "
            "предусмотренные в п.п. 2.12 и 2.13.\n"
            "2.16. Если заявлено требование, Страховщик освобождается от выплаты возмещения.\n"
            "2.17. Уплата неустойки не освобождает от исполнения обязательств.")
        result = self.overview(policy)
        self.assertEqual(result["status"], "answered")
        self.assertIn("ограничения выплаты", result["message"])
        self.assertEqual(result["exclusion_sources"], [[0], [1], [2]])
        self.assertEqual([c["source"]["clause_number"] for c in result["citations"]], ["2.12", "2.14", "2.16"])
        for citation in result["citations"]:
            self.assertEqual(citation["source"]["page"], 2)
            self.assertIn(citation["quote"], policy.pages[1].text)

    def test_no_explicit_exclusions_does_not_infer_coverage(self):
        answer = self.overview(policy_with_pages("Страховая сумма — 100 000 рублей."))
        self.assertEqual(answer["status"], "insufficient_evidence")
        self.assertFalse(answer.get("citations"))

    def test_specific_question_still_uses_normal_case_routing(self):
        facts = "Какие есть исключения при ДТП, если я был за рулём?"
        policy = policy_with_pages("1. Ущерб от гонок не покрывается.")
        model = DocumentModel(lambda _: None, "out_of_scope")
        with patch("policy_analysis.analysis.read_uploaded_policy", return_value=policy):
            answer = analyze({"facts": facts}, lambda: model)
        self.assertEqual(len(model.calls), 1)
        self.assertEqual(answer["status"], "out_of_scope")
