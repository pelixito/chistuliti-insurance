import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from policy_analysis.analysis import analyze
from policy_analysis.document_questions import _ranked_fragments
from test_retrieval import policy_with_pages


class DocumentModel:
    def __init__(self, answer, event_id="document_question", search_query=None, supported=True):
        self.answer = answer
        self.event_id = event_id
        self.search_query = search_query
        self.supported = supported
        self.calls = []

    def invoke(self, messages):
        self.calls.append(messages)
        if len(self.calls) == 1:
            data = {"event_id": self.event_id, "search_query": self.search_query}
        elif len(self.calls) == 2:
            data = self.answer(json.loads(messages[-1].content))
        else:
            data = {"supported": self.supported}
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

    def test_question_about_notice_under_a_specific_clause_stays_document_question(self):
        self.policy = policy_with_pages("11.2.6. Если найдено транспортное средство, необходимо сообщить страховщику.")

        def answer(data):
            passage = data["passages"][0]
            return {"status": "answered", "answer": "Нужно сообщить страховщику, что ТС найдено.",
                    "citations": [{"index": passage["index"], "quote": passage["text"]}]}

        result = self.send("Если машину нашли, что по пункту 11.2.6 нужно сообщить страховщику?",
                           DocumentModel(answer, "theft"))
        self.assertEqual(result["status"], "answered")
        self.assertIsNone(result["verdict"])

    def test_filing_deadline_does_not_answer_a_review_deadline_question(self):
        quote = "3.1. Страхователь подаёт заявление в течение 5 календарных дней."
        self.policy = policy_with_pages(quote)

        def answer(data):
            return {"status": "answered", "answer": "Заявление подаётся в течение 5 календарных дней.",
                    "citations": [{"index": data["passages"][0]["index"], "quote": quote}]}

        question = "В какой срок рассматривается заявление о выплате по риску Повреждение КАСКО?"
        result = self.send(question, DocumentModel(answer))
        self.assertEqual(result["status"], "insufficient_evidence")
        self.assertNotIn("5 календарных", result["message"])

    def test_document_question_uses_linked_rules_only_after_the_contract(self):
        policy = policy_with_pages("Применяются правила КАСКО АО «Страховщик А» редакции 1.")
        rules = policy_with_pages("12.1. Уведомить страховщика нужно в течение 2 рабочих дней.")
        class AnswerModel:
            def invoke(self, messages):
                content = messages[-1].content
                if not content.startswith("{"):
                    result = {"event_id": "document_question"}
                else:
                    data = json.loads(content)
                    passages = data.get("passages", [])
                    if data.get("quotes"):
                        result = {"supported": True}
                    elif rule := next((p for p in passages if p["clause_number"] == "12.1"), None):
                        result = {"status": "answered", "answer": "В течение 2 рабочих дней.",
                                  "citations": [{"index": rule["index"], "quote": rule["text"]}]}
                    else:
                        result = {"status": "insufficient_evidence"}
                return SimpleNamespace(content=json.dumps(result, ensure_ascii=False))
        with patch("policy_analysis.analysis.read_uploaded_policy", return_value=policy), \
             patch("policy_analysis.analysis.find_registered_rules", return_value=rules):
            result = analyze({"facts": "Какой срок уведомления?"}, AnswerModel)
        self.assertEqual(result["status"], "answered")
        self.assertEqual(result["citations"][0]["source"]["document_kind"], "rules")
        self.assertIsNone(result["verdict"])

    def test_notification_question_is_not_a_theft_claim(self):
        self.policy = policy_with_pages("11.2.6. Если известен адрес найденного ТС, сообщите страховщику незамедлительно.")

        class NoticeModel:
            def invoke(self, messages):
                content = messages[-1].content
                if not content.startswith("{"):
                    response = {"event_id": "theft"}
                else:
                    data = json.loads(content)
                    response = {"supported": True} if "quotes" in data else {
                        "status": "answered", "answer": "Нужно сообщить страховой сразу.",
                        "citations": [{"index": 0, "quote": data["passages"][0]["text"]}],
                    }
                return SimpleNamespace(content=json.dumps(response, ensure_ascii=False))

        with patch("policy_analysis.analysis.read_uploaded_policy", return_value=self.policy):
            result = analyze({"facts": "Машину уже нашли, но её не вернули. Мне ждать или надо что-то сделать со страховой по этому документу?"},
                             NoticeModel)
        self.assertEqual(result["status"], "answered")
        self.assertEqual(result["citations"][0]["source"]["clause_number"], "11.2.6")

    def test_document_question_during_a_pending_date_keeps_the_claim(self):
        self.policy = policy_with_pages("3.1. Страхователю нужно подать заявление и паспорт.")
        payload = {"facts": "Мою машину угнали со стоянки.", "event_id": "theft",
                   "pending_question": "Какова дата страхового события (ДД.ММ.ГГГГ)?",
                   "message": "Какие документы нужно принести?"}
        requests = []

        class DocumentDetourModel:
            def invoke(self, messages):
                data = json.loads(messages[-1].content)
                requests.append(data)
                if "passages" in data:
                    response = {"status": "answered", "answer": "Заявление и паспорт.",
                                "citations": [{"index": 0, "quote": data["passages"][0]["text"]}]}
                else:
                    response = {"supported": True}
                return SimpleNamespace(content=json.dumps(response, ensure_ascii=False))

        with patch("policy_analysis.analysis.read_uploaded_policy", return_value=self.policy):
            result = analyze(payload, DocumentDetourModel)
        self.assertEqual(result["status"], "answered")
        self.assertNotIn("case_state", result)
        self.assertEqual(requests[0]["question"], payload["message"])
        self.assertIn("угнали", requests[0]["incident_context"])
        self.assertEqual(len(requests), 2)

    def test_deadline_is_answered_from_pdf_without_rule_edition(self):
        def answer(data):
            passage = next(p for p in data["passages"] if p["clause_number"] == "2.2")
            return {"status": "answered", "answer": "В течение 10 рабочих дней после подготовки всех документов.",
                    "citations": [{"index": passage["index"], "quote": "в течение 10 рабочих дней после получения и составления всех необходимых документов"}]}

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

    def test_true_quote_does_not_allow_a_different_deadline(self):
        model = DocumentModel(lambda data: {"status": "answered", "answer": "Платят в течение 30 рабочих дней.",
                                           "citations": [{"index": 0, "quote": "в течение 10 рабочих дней"}]})
        result = self.send("Какой срок выплаты?", model)
        self.assertEqual(result["status"], "insufficient_evidence")
        self.assertEqual(len(model.calls), 2)

    def test_answer_rejected_when_evidence_verifier_disagrees(self):
        model = DocumentModel(lambda data: {"status": "answered", "answer": "Документы можно не подавать.",
                                           "citations": [{"index": 0, "quote": "после получения и составления всех необходимых документов"}]},
                              supported=False)
        result = self.send("Можно ли не подавать документы?", model)
        self.assertEqual(result["status"], "insufficient_evidence")
        payload = json.loads(model.calls[2][-1].content)
        self.assertEqual(payload["quotes"], ["после получения и составления всех необходимых документов"])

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
        self.assertEqual(len(model.calls), 1)

    def test_claim_follow_up_cannot_bypass_the_unsupported_event_check(self):
        model = DocumentModel(None, "unsupported")
        payload = {
            "facts": "Капот заломан, причину пока не понимаю. Можно через каско?",
            "clarifications": [{"question": "Что именно произошло с автомобилем?",
                                "answer": "Машина сгорела в гараже."}],
        }
        with patch("policy_analysis.analysis.read_uploaded_policy", return_value=self.policy):
            result = analyze(payload, lambda: model)
        self.assertEqual(result["status"], "insufficient_evidence")
        self.assertIn("вида события", result["message"])
        self.assertEqual(len(model.calls), 1)

    def test_specific_payout_ask_cannot_get_a_document_answer_from_general_rules(self):
        self.policy = policy_with_pages("ПРАВИЛА СТРАХОВАНИЯ КАСКО", "3.2. Покрывается ущерб от столкновения.")
        model = DocumentModel(None, "document_question")
        result = self.send("Сосед въехал в бампер на парковке. Это выплатят?", model)
        self.assertEqual(result["status"], "insufficient_evidence")
        self.assertEqual(len(model.calls), 1)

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
        self.assertIn("редакцию", result["message"].lower())

    def test_application_checklist_keeps_its_clause_number(self):
        policy = policy_with_pages(
            "3.1. При наступлении страхового случая,\n"
            "Выгодоприобретателем представляется:\n"
            "а) заявление о выплате;\nб) документ, удостоверяющий личность.\n"
            "3.2. Наследники представляют свои документы."
        )
        self.assertIn("б) документ", policy.clause_fragments[0].text)
        self.assertEqual(policy.clause_fragments[0].source.clause_number, "3.1")

    def test_effective_date_question_includes_entry_into_force_clause(self):
        policy = policy_with_pages(
            "6.4. Договор вступает в силу после уплаты страховой премии.",
            "\n".join(f"8.{i}. Правила определяют действие договора страхования и момент произошедшего события." for i in range(1, 25)),
        )
        passages = _ranked_fragments(policy, "С какого момента начинается действие страхования по правилам?")
        self.assertIn("6.4", [fragment.source.clause_number for fragment in passages.values()])

    def test_model_filter_is_explained_without_an_http_error(self):
        model = DocumentModel(None)
        invoke = model.invoke

        def filter_answer(messages):
            if model.calls:
                return SimpleNamespace(content="Запрос остановлен фильтром.", response_metadata={"finish_reason": "blacklist"})
            return invoke(messages)

        model.invoke = filter_answer
        result = self.send("Что написано о хищении?", model)
        self.assertEqual(result["status"], "insufficient_evidence")
        self.assertIn("фильтр", result["message"].casefold())

    def test_filtered_procedure_question_returns_local_evidence_without_a_verdict(self):
        self.policy = policy_with_pages(
            "11.2.6. Незамедлительно сообщить страховщику, если стало известно местонахождение похищенного автомобиля.",
            "12.1. Страховая премия оплачивается до начала периода страхования.",
        )
        class FilteredNoticeModel:
            def invoke(self, messages):
                content = messages[-1].content
                if not content.startswith("{"):
                    return SimpleNamespace(content='{"event_id": "theft"}')
                return SimpleNamespace(content="", response_metadata={"finish_reason": "blacklist"})
        result = self.send("Машину уже нашли. Мне ждать или надо сообщить страховой?", FilteredNoticeModel())
        self.assertEqual(result["status"], "insufficient_evidence")
        self.assertIsNone(result["verdict"])
        self.assertIn("11.2.6", [item["source"]["clause_number"] for item in result["citations"]])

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
