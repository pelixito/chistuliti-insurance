"""Регрессии на структуре документов. Никаких внешних запросов."""
import unittest
import csv
import io
from hashlib import sha256
from unittest.mock import patch
from zipfile import ZipFile

from policy_analysis.agent.product import policy_product
from policy_analysis.analysis import analyze, read_linked_rules
from policy_analysis.profile import is_rules_document, profile
from test_agent_audit import Recorder
from test_policy_analysis import Model
from test_retrieval import policy_with_pages


class ArchiveProbe(unittest.TestCase):
    def test_separate_origins_and_keep_integrity_errors(self):
        from checks.policy_scope_probe import probe
        data = io.BytesIO()
        csvfile = io.StringIO()
        writer = csv.writer(csvfile)
        writer.writerow(["ID", "PDF", "Вид", "Происхождение", "SHA-256"])
        with ZipFile(data, "w") as archive:
            for name in ("real", "SYN-1", "broken"):
                archive.writestr(name + ".pdf", b"pdf")
                writer.writerow([name, name + ".pdf", "ДМС",
                                 "Учебный" if name.startswith("SYN") else "Из исходного архива",
                                 "0" * 64 if name == "broken" else sha256(b"pdf").hexdigest()])
            archive.writestr("contracts.csv", csvfile.getvalue().encode("utf-8-sig"))
        with patch("checks.policy_scope_probe.read_policy_pdf_bytes",
                   return_value=policy_with_pages("Полис ДМС")) as reader:
            result = probe(data)
        self.assertEqual(reader.call_count, 2)
        self.assertEqual(result["public"], {"matched": 1, "error": 1})
        self.assertEqual(result["synthetic"], {"matched": 1})
        self.assertEqual(result["review"], {"broken": "error"})


class DocumentScope(unittest.TestCase):
    def test_free_text_accident_with_osago_regulation_allows_only_general_explanation(self):
        heading = ("Банк России № 123-П Положение о правилах обязательного страхования "
                   "гражданской ответственности владельцев транспортных средств")
        document = policy_with_pages(heading, "Полис ОСАГО № ___")
        for route in ("accident", "document_case"):
            for status in ("answered", "insufficient_evidence"):
                with self.subTest(route=route, status=status), patch(
                    "policy_analysis.analysis.read_uploaded_policy", return_value=document
                ), patch("policy_analysis.analysis.answer_document_question",
                         return_value={"status": status, "verdict": None, "message": "Справка."}) as answer:
                    reply = analyze({"facts": "Я попал в ДТП. Кто возмещает ущерб?", "pdf_base64": "fixture"},
                                    lambda: Model([], route))
                    answer.assert_called_once()
                    self.assertTrue(answer.call_args.kwargs["reference_only"])
                    self.assertIsNone(answer.call_args.kwargs["rules"])
                    self.assertIsNone(reply["verdict"])
                    self.assertEqual(reply["status"], status)
                    if status == "insufficient_evidence":
                        self.assertEqual(reply["citations"][0]["quote"], heading.split("-П ")[1])

    def test_osago_regulation_and_its_blank_appendix_are_not_a_personal_policy(self):
        title = ("ПОЛОЖЕНИЕ\nО\u00a0правилах обязательного страхования гражданской\n"
                 "ответственности владельцев транспортных средств")
        heading = "Вестник Банка России\n25 мая 2023 года № 123-П\n" + title
        document = policy_with_pages(" ", heading + "\nГлава 1", "Приложение 1\nПолис ОСАГО № ___")
        self.assertTrue(is_rules_document(document))
        with patch("policy_analysis.analysis.read_uploaded_policy", return_value=document):
            card = analyze({"mode": "profile"}, lambda: self.fail())
            self.assertEqual(card["fields"], [])
            hint, = card["risks"]
            self.assertIn("заполненн", hint["value"])
            citation, = hint["citations"]
            self.assertEqual(citation["quote"], title)
            self.assertEqual(citation["source"]["page"], 2)
            result = analyze({"facts": "ДТП", "event_id": "accident"}, lambda: self.fail())
            self.assertIsNone(result["verdict"])
        for prefix in ("Полис ОСАГО № 123\n", "Договор страхования\n"):
            self.assertFalse(is_rules_document(policy_with_pages(prefix + heading)))

    def test_company_header_and_insurance_draft_stop_personal_analysis(self):
        for prefix, title in (
            ("ООО «СК Пример»\n58\n", "Приложение №8 ОБРАЗЕЦ ДОГОВОРА"),
            ("АО «Пример»\n", "Приложение №9 ОБРАЗЕЦ ПОЛИСА"),
            ("", "Проект договора\nстрахования средств транспорта и гражданской ответственности"),
            ("", "Проект типового договора страхования"),
        ):
            document = policy_with_pages(prefix + title + "\nПрограмма страхования")
            with self.subTest(title=title), patch("policy_analysis.analysis.read_uploaded_policy",
                                                   return_value=document):
                card = analyze({"mode": "profile"}, lambda: self.fail("Модель не нужна"))
                hint, = card["risks"]
                citation, = hint["citations"]
                self.assertTrue(citation["quote"].startswith(title.splitlines()[0]))
                self.assertIn(citation["quote"], document.pages[0].text)
                self.assertIn("полис", hint["value"])
                answer = analyze({"event_id": "accident", "facts": "ДТП"}, lambda: self.fail())
                self.assertIsNone(answer["verdict"])

    def test_project_reference_in_policy_does_not_make_it_a_draft(self):
        policy = policy_with_pages("Полис КАСКО\nПроект договора страхования направлен ранее.")
        model = Recorder()
        profile(policy, None, model)
        self.assertTrue(model.requests)

    def test_application_after_running_header_is_a_blank_form(self):
        for heading in (
            "Правила страхования средств автотранспорта (КАСКО) 19\nПриложение 2\nДоговор страхования № ___",
            "Правила добровольного медицинского страхования\n69\nПриложение № 11.1\n"
            "к Правилам добровольного медицинского страхования\nОбразец\nДоговор № ___",
            "Приложение №8\nОБРАЗЕЦ ПОЛИСА по программе страхования",
        ):
            with self.subTest(heading=heading), patch("policy_analysis.analysis.read_uploaded_policy",
                                                     return_value=policy_with_pages(" ", heading)) as read:
                document = read.return_value
                self.assertFalse(is_rules_document(document))
                card = analyze({"mode": "profile"}, lambda: self.fail("Модель не нужна"))
                self.assertIn("бланк", card["rules_notice"].lower())
                source = card["risks"][0]["citations"][0]
                self.assertEqual(source["source"]["page"], 2)
                self.assertIn(source["quote"], heading)
                self.assertIn("Приложение", source["quote"])
                self.assertFalse(card["fields"])
                result = analyze({"facts": "ДТП", "event_id": "accident"}, lambda: self.fail())
                self.assertIsNone(result["verdict"])
                self.assertIn("заполненн", result["message"])

    def test_form_allows_questions_about_text(self):
        form = policy_with_pages("Приложение 2\nОбразец договора страхования № ___")
        with patch("policy_analysis.analysis.read_uploaded_policy", return_value=form), patch(
            "policy_analysis.analysis.answer_document_question", return_value={"status": "answered"}
        ) as answer:
            analyze({"facts": "Что означает условие?"}, lambda: Model([], "document_question"))
            answer.assert_called_once()

    def test_complete_rules_and_filled_appendix_are_not_blank_forms(self):
        heading = "Правила страхования ТС\n"
        self.assertTrue(is_rules_document(policy_with_pages(heading + "Приложение 1\nПеречень исключений")))
        self.assertTrue(is_rules_document(policy_with_pages(heading + "Общие положения",
                                                          "Приложение 2\nОбразец договора № ___")))
        with patch("policy_analysis.profile.known_rules_pdf", return_value=True):
            self.assertTrue(is_rules_document(policy_with_pages(heading + "Приложение 2\nОбразец договора")))
        filled = policy_with_pages("Приложение 2\nДоговор страхования № 123\n1. ДТП покрывается.")
        model = Recorder()
        profile(filled, None, model)
        self.assertTrue(model.requests)


class ProductScope(unittest.TestCase):
    def test_classifier_knows_medical_context_without_reading_passages_into_its_prompt(self):
        question = "Нужно согласовать обследование заранее?"
        for kind in ("ДМС", "КАСКО", "ОСАГО"):
            document = policy_with_pages("Полис " + kind, "1. Контрольная строка документа.")
            model = Model([], "document_question")
            with patch("policy_analysis.analysis.read_uploaded_policy", return_value=document) as read, patch(
                "policy_analysis.analysis.answer_document_question", return_value={"status": "answered"}
            ), patch.object(model, "invoke", wraps=model.invoke) as invoke:
                analyze({"facts": question, "pdf_base64": "fixture"}, lambda: model)
                messages = invoke.call_args_list[0].args[0]
                self.assertIn("Вид документа по тексту PDF — " + kind, messages[0].content)
                self.assertEqual(messages[1].content, question)
                self.assertNotIn("Контрольная строка", str(messages))
                read.assert_called_once()

    def test_product_precedes_acceptance_and_answer_does_not_repeat_question(self):
        question = "Чей ущерб нужно проверить?"
        policy = policy_with_pages("Полис ОСАГО", "Правила страхования в редакции на дату акцепта.")
        prior = [{"question": question, "answer": "Другого водителя."}]
        result = {"status": "answered", "verdict": None, "message": "Сверьте условия.",
                  "question": question, "citations": [{"quote": "Условия"}]}
        with patch("policy_analysis.analysis.read_uploaded_policy", return_value=policy), patch(
            "policy_analysis.analysis.answer_document_question", return_value=result
        ) as answer, patch("policy_analysis.analysis.rule_reference", return_value=(True, None)):
            reply = analyze({"facts": "ДТП", "clarifications": prior}, lambda: Model([], "accident"))
        self.assertEqual(reply["status"], "answered")
        self.assertEqual(reply["citations"], result["citations"])
        self.assertNotIn("question", reply)
        self.assertEqual(answer.call_args.kwargs["mode"], "case")

    def test_product_case_can_clarify_and_unrelated_questions_remain_blocked(self):
        from policy_analysis.analysis import classify_request
        self.assertEqual(classify_request("Как это оплатят?", Model([], "document_case"),
                                          product="dms")[0], "document_case")
        with self.assertRaises(ValueError):
            classify_request("Как это оплатят?", Model([], "document_case"))
        for kind in ("ДМС", "ОСАГО"):
            policy = policy_with_pages("Полис " + kind)
            with patch("policy_analysis.analysis.read_uploaded_policy", return_value=policy), patch(
                "policy_analysis.analysis.answer_document_question",
                return_value={"status": "answered", "question": "Что произошло?", "verdict": None}
            ) as answer:
                reply = analyze({"facts": "Как это оплатят?", "pdf_base64": "fixture"},
                                lambda: Model([], "document_case"))
                self.assertEqual(reply.get("question"), "Что произошло?")
                self.assertEqual(answer.call_args.kwargs["mode"], "case")
                off_topic = analyze({"facts": "Напиши код", "pdf_base64": "fixture"},
                                    lambda: Model([], "out_of_scope"))
                self.assertEqual(off_topic["status"], "out_of_scope")
                answer.assert_called_once()

    def test_reference_only_questions_cannot_assign_a_personal_policy(self):
        from test_document_questions import DocumentModel

        text = "1. ДТП покрывается."
        document = policy_with_pages("Правила страхования ТС", text)
        for wording, allowed in (("Ваш полис покрывает ДТП.", False),
                                 ("Правила предусматривают покрытие ДТП.", True)):
            model = DocumentModel(lambda data: {"status": "answered", "answer": wording,
                                  "citations": [{"index": 1, "quote": text}]})
            with patch("policy_analysis.analysis.read_uploaded_policy", return_value=document):
                reply = analyze({"facts": "Что сказано о ДТП?"}, lambda: model)
            self.assertEqual(reply["status"] == "answered", allowed)
            self.assertIsNone(reply["verdict"])
            self.assertIn("справочный", model.calls[1][0].content)
            if allowed:
                self.assertIn("справочный", model.calls[2][-1].content)
                self.assertEqual(reply["citations"][0]["quote"], text)
            else:
                self.assertNotIn(wording, reply["message"])

    def test_standard_medical_followup_allows_a_definition(self):
        question = "Какую медицинскую услугу вы хотите проверить по программе ДМС?"
        payload = {"facts": "Как это оплатят?", "clarifications": [
            {"question": question, "answer": "Что такое лимит?"}]}
        reply = analyze(payload, lambda: self.fail("Не нужен повторный вызов модели"))
        self.assertIn("Лимит", reply["message"])
        self.assertEqual(reply["question"], question)

    def test_kasko_distinguishes_legal_and_accident_references_from_a_second_policy(self):
        for condition in (
            "По Федеральному закону № 40-ФЗ «Об\nобязательном страховании гражданской ответственности\n"
            "владельцев транспортных средств»",
            "ДТП при отсутствии полиса ОСАГО у виновника события.",
            "У водителя ТС, признанного виновником ДТП, отсутствует / просрочен\nполис ОСАГО.",
        ):
            with self.subTest(condition=condition):
                kasko = "Полис-оферта КАСКО\n" + condition
                self.assertEqual(policy_product(policy_with_pages(kasko)), "kasko")
                for other in ("Полис ОСАГО", "Полис ДМС", "В комплект входит ОСАГО"):
                    self.assertEqual(policy_product(policy_with_pages(kasko + "\n" + other)), "mixed")
        self.assertEqual(policy_product(policy_with_pages(
            "Полис КАСКО на условиях Программы добровольного медицинского страхования.")), "mixed")

    def test_split_policy_number_and_late_bundle(self):
        policy = "Страховой полис № \nКАСКО Дата заключения\n" + (
            "Федерального закона от 01.01.2000 № 1-ФЗ «Об\nобязательном страховании гражданской "
            "ответственности\nвладельцев транспортных средств»")
        self.assertEqual(policy_product(policy_with_pages(policy)), "kasko")
        for extra in ("В комплект входит ОСАГО.", "В комплект входят КАСКО и ОСАГО.",
                      "В комплект входят полисы КАСКО, ДМС."):
            self.assertEqual(policy_product(policy_with_pages(policy, extra)), "mixed")

    def test_conflicting_registry_identity_cannot_bind_osago_rules_to_kasko(self):
        policy = policy_with_pages(
            "Правила добровольного страхования транспортных средств\n"
            "Применяются правила страхования в редакции 2.",
            "У водителя ТС, признанного виновником ДТП, отсутствует\nполис ОСАГО, ущерб подтверждён.",
            "При этом полис КАСКО действует.",
        )
        self.assertEqual(policy_product(policy), "kasko")
        with patch("policy_analysis.analysis.registered_rules") as download, patch(
            "policy_analysis.analysis.read_uploaded_policy"
        ) as attachment:
            self.assertIsNone(read_linked_rules(policy, {}))
            self.assertIsNone(read_linked_rules(policy, {"rules_document": {}}))
            download.assert_not_called()
            attachment.assert_not_called()
        with patch("policy_analysis.analysis.read_uploaded_policy", return_value=policy):
            card = analyze({"mode": "profile"}, Recorder)
            self.assertIn("вид страхования", card["rules_notice"])
            self.assertFalse(any("Приложите PDF" in risk["value"] for risk in card["risks"]))
            result = analyze({"event_id": "accident", "facts": "ДТП"}, Recorder)
            self.assertFalse(result.get("requires_rules"))
            self.assertIn("вид страхования", result["message"])

    def test_contract_scope_beyond_header_selects_osago_or_dms(self):
        contract = "Договор\n" + "Условия заключения договора. " * 55
        osago = ("1. Страховщик оказывает услуги по страхованию на условиях и в соответствии с Правилами "
                 "обязательного страхования гражданской ответственности владельцев транспортных средств.")
        dms = "Приложение 1 к Полису добровольного медицинского страхования № 7"
        for clause, expected in (
            (osago, "osago"), (dms, "dms"),
            ("Лицензия по обязательному страхованию гражданской ответственности.", "unknown"),
            ("К Правилам медицинского страхования.", "unknown"),
            ("Страховщик не оказывает услуги по страхованию на условиях и в соответствии с "
             "Правилами обязательного страхования гражданской ответственности владельцев ТС.", "unknown"),
        ):
            with self.subTest(clause=clause):
                self.assertEqual(policy_product(policy_with_pages(contract, clause)), expected)
        self.assertEqual(policy_product(policy_with_pages("Полис КАСКО", osago)), "mixed")

    def test_conflicting_title_does_not_download_wrong_product(self):
        policy = policy_with_pages("В комплект входит ДМС\nПолис КАСКО\nСтраховщик: Ингосстрах\n"
                                   "Применяются правила страхования в редакции от 13.05.2025.")
        with patch("policy_analysis.analysis.registered_rules") as download:
            self.assertIsNone(read_linked_rules(policy, {}))
            download.assert_not_called()

    def test_osago_fallback_is_not_repeated_after_an_answer(self):
        document = policy_with_pages("Полис ОСАГО")
        with patch("policy_analysis.analysis.read_uploaded_policy", return_value=document), patch(
            "policy_analysis.analysis.answer_document_question",
            return_value={"status": "insufficient_evidence", "verdict": None}
        ):
            request = {"facts": "ДТП"}
            result = analyze(request, lambda: Model([], "accident"))
            self.assertIn("Чей ущерб", result["question"])
            request["clarifications"] = [{"question": result["question"], "answer": "Мне пока неизвестно."}]
            resumed = analyze(request, lambda: Model([], "accident"))
            self.assertFalse(resumed.get("question"))
            self.assertIsNone(resumed["verdict"])

    def test_audit_search_and_card_fields_follow_product(self):
        for product, field, topic in (
            ("ДМС", "Программа ДМС", "клиник"), ("ОСАГО", "Объект страхования", "потерпевш"),
            ("КАСКО", "Допущенные водители", "угон"),
        ):
            document = policy_with_pages(f"Полис {product}")
            rules = policy_with_pages("1. Условия программы.")
            model = Recorder()
            with self.subTest(product=product), patch(
                "policy_analysis.profile.ranked_rule_fragments", return_value={}
            ) as query:
                profile(document, rules, model)
                self.assertIn(topic, query.call_args.args[1].lower())
                self.assertIn(field, model.requests[0]["fields"])
                if product != "КАСКО":
                    self.assertNotIn("КАСКО", query.call_args.args[1])
                    self.assertNotIn("угон", query.call_args.args[1])
                if product == "ДМС":
                    self.assertNotIn("Допущенные водители", model.requests[0]["fields"])

    def test_medical_program_cannot_be_inferred_from_public_rules(self):
        policy = policy_with_pages("Полис ДМС")
        rules = policy_with_pages("1. Программа Базовая.")
        field = {"label": "Программа ДМС", "value": "Базовая",
                 "citations": [{"index": 1, "quote": "Программа Базовая."}]}
        model = Recorder({"fields": [field]})
        self.assertFalse(profile(policy, rules, model)["fields"])
        policy = policy_with_pages("Полис ДМС", "1. Программа Базовая.")
        self.assertEqual(profile(policy, None, Recorder({"fields": [field]}))["fields"][0]["value"], "Базовая")

    def test_other_products_never_use_auto_damage_verdict(self):
        for title in ("Полис ОСАГО", "Полис ДМС", "Полис КАСКО и ОСАГО",
                      "По Правилам добровольного страхования транспортных средств\nПолис ОСАГО"):
            document = policy_with_pages(title, "1. ДТП покрывается.")
            with self.subTest(title=title), patch("policy_analysis.analysis.read_uploaded_policy",
                                                   return_value=document), patch(
                "policy_analysis.analysis.answer_document_question",
                return_value={"status": "answered", "verdict": None}
            ) as answer, patch("policy_analysis.analysis.run_agent", side_effect=AssertionError):
                result = analyze({"facts": "ДТП на перекрёстке"}, lambda: Model([], "accident"))
                self.assertIsNone(result["verdict"])
                self.assertEqual(answer.call_args.kwargs["mode"], "case")

    def test_ambiguous_documents_never_assume_kasko_or_osago(self):
        for title in ("Полис КАСКО и ОСАГО", "Договор страхования",
                      "По Правилам добровольного страхования транспортных средств\nПолис ОСАГО"):
            with self.subTest(title=title), patch("policy_analysis.profile.ranked_rule_fragments",
                                                  return_value={}) as search:
                profile(policy_with_pages(title), policy_with_pages("Условия"), Recorder())
                self.assertNotRegex(search.call_args.args[1], "КАСКО|ОСАГО|ДМС|угон")

    def test_missing_evidence_for_identified_case_does_not_restart_intake(self):
        for kind, facts, hint in (
            ("ДМС", "Разрешили УЗИ в клинике. Оплатят ли процедуру?", "программ"),
            ("ОСАГО", "Я задел чужое ограждение. Покроют его ремонт?", "ответственност"),
        ):
            policy = policy_with_pages("Полис " + kind)
            with self.subTest(kind=kind), patch("policy_analysis.analysis.read_uploaded_policy",
                                                return_value=policy), patch(
                "policy_analysis.analysis.answer_document_question",
                return_value={"status": "insufficient_evidence", "verdict": None}
            ):
                reply = analyze({"facts": facts, "pdf_base64": "fixture"}, lambda: Model([], "document_case"))
                self.assertEqual(reply["status"], "insufficient_evidence")
                self.assertIsNone(reply["verdict"])
                self.assertFalse(reply.get("question"))
                self.assertIn(hint, reply["message"])

    def test_only_one_unambiguous_json_route(self):
        from types import SimpleNamespace
        from policy_analysis.analysis import classify_request

        def route(content):
            model = SimpleNamespace(invoke=lambda _: SimpleNamespace(content=content))
            return classify_request("Что входит в программу?", model, product="dms")

        with self.assertRaises(ValueError):
            route('{"event_id":"document_question","event_id":"out_of_scope"}')
        self.assertEqual(route('```json\n{"event_id":"document_question"}\n```'), ("document_question", ""))

    def test_medical_question_is_not_about_a_car(self):
        document = policy_with_pages("Полис ДМС", "1. Лечение по направлению.")
        with patch("policy_analysis.analysis.read_uploaded_policy", return_value=document), patch(
            "policy_analysis.analysis.answer_document_question",
            return_value={"status": "insufficient_evidence", "verdict": None}
        ):
            result = analyze({"facts": "А что в моём случае?"}, lambda: Model([], "unclear"))
            self.assertNotIn("автомобил", result["question"])
            self.assertIn("услуг", result["question"])


class AcceptanceDate(unittest.TestCase):
    def setUp(self):
        self.document = policy_with_pages(
            "Полис КАСКО", "3. Применяются правила страхования в редакции, действующей на дату акцепта."
        )
        self.read = self.enterContext(patch("policy_analysis.analysis.read_uploaded_policy",
                                            return_value=self.document))
        self.request = {"facts": "Вчера попал в ДТП."}

    def run_case(self):
        return analyze(self.request, lambda: Model([], "accident"))

    def test_date_followup_is_asked_once_with_evidence(self):
        result = self.run_case()
        self.assertIn("акцепт", result["question"])
        self.assertEqual(result["citations"][0]["source"]["page"], 2)
        self.assertIn(result["citations"][0]["quote"], self.document.pages[1].text)
        for reply in ("Не знаю", "13.05.2025", "31.02.2025"):
            self.request["clarifications"] = [{"question": result["question"], "answer": reply}]
            with self.subTest(reply=reply), patch("policy_analysis.analysis.registered_rules") as lookup:
                resumed = self.run_case()
                self.assertIsNone(resumed["verdict"])
                self.assertFalse(resumed.get("question"))
                self.assertIn("страховщик", resumed["message"])
                self.assertEqual("13.05.2025" in resumed["message"], reply == "13.05.2025")
                self.assertNotIn("31.02.2025", resumed["message"])
                lookup.assert_not_called()

    def test_claim_date_is_not_the_acceptance_date(self):
        self.request["facts"] = "14.11.2025 попал в ДТП."
        self.assertIn("акцепт", self.run_case()["question"])
        self.request["facts"] += " Дата акцепта 10.01.2025."
        result = self.run_case()
        self.assertFalse(result.get("question"))
        self.assertIn("10.01.2025", result["message"])

    def test_generic_rules_and_other_dates_do_not_trigger_question(self):
        self.read.return_value = policy_with_pages(
            "Применяются правила страхования. Возраст на дату акцепта должен быть от 18 лет.")
        self.assertFalse(self.run_case().get("question"))

    def test_card_points_to_missing_date_even_without_model_findings(self):
        card = profile(self.document, None, Recorder())
        self.assertIn("акцепт", card["risks"][0]["value"])
        self.assertEqual(card["risks"][0]["citations"][0]["source"]["page"], 2)
