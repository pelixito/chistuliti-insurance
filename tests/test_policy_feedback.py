import unittest
from unittest.mock import patch

from policy_analysis.analysis import analyze, read_linked_rules
from policy_analysis.document_questions import _ranked_fragments, deductible_excerpt
from policy_analysis.privacy import sensitive_parts
from policy_analysis.public_rules import alfa_edition
from test_retrieval import policy_with_pages


class PolicyFeedbackTests(unittest.TestCase):
    def test_deductible_variants_share_the_original_quote(self):
        policy = policy_with_pages("1. КАСКО", "2. Безусловная франшиза составляет 15 000 руб.")
        with patch("policy_analysis.analysis.read_uploaded_policy", return_value=policy):
            for question in ("Какая франшиза?", "Какая франшиза указана в полисе?"):
                result = analyze({"facts": question, "pdf_base64": "mock"}, lambda: None)
                self.assertEqual(result["status"], "answered")
                self.assertIn("15 000", result["message"])
                self.assertEqual(result["citations"][0]["source"]["page"], 2)
        self.assertIsNone(deductible_excerpt(policy_with_pages("Франшиза 10 руб.", "Франшиза 20 руб.")))

    def test_insured_label_is_not_a_name(self):
        for label in ("Застрахованный", "ЗАСТРАХОВАННЫЙ"):
            parts = list(sensitive_parts("ФИО: " + label + ": Иванов Иван Иванович"))
            self.assertIn(label, "".join(s for s, kind in parts if not kind))
            self.assertIn("Иванов Иван Иванович", [s for s, kind in parts if kind])

    def test_official_dms_requires_insurer_and_exact_edition(self):
        text = ("Полис ДМС\nСтраховщик: ООО «АльфаСтрахование - Жизнь»\n"
                "Применяются Правила добровольного комплексного медицинского страхования и страхования "
                "от несчастных случаев и болезней")
        self.assertIsNone(alfa_edition(policy_with_pages(text)))
        text += " в редакции от 30.11.2026"
        self.assertIsNone(alfa_edition(policy_with_pages(text.replace(" - Жизнь", ""))))
        with patch("policy_analysis.analysis.alfa_rules") as load:
            self.assertIs(read_linked_rules(policy_with_pages(text), {}), load.return_value)
            load.assert_called_once_with("2026-11-30")

    def test_dms_date_must_be_unambiguous(self):
        text = ("Полис ДМС\nСтраховщик: ООО «АльфаСтрахование-Жизнь»\n"
                "Правила добровольного комплексного медицинского страхования и страхования "
                "от несчастных случаев и болезней в редакции, действующей на дату заключения договора. "
                "Дата заключения договора: ")
        self.assertEqual(alfa_edition(policy_with_pages(text + "15.12.2026")), "2026-11-30")
        self.assertIsNone(alfa_edition(policy_with_pages(text + "30.11.2026")))

    def test_specific_passages_survive_context_limit(self):
        from policy_analysis.document_questions import _key_conditions
        for question, clause in (
            ("Покрывается ли ограбление в Волгограде?", "Грабёж имущества."),
            ("Действует ли полис в Казахстане?", "Территория страхования — Россия."),
            ("Машину угнали", "Хищение автомобиля."),
            ("Машина сломалась", "Поломка без внешнего воздействия."),
            ("Покрывается ли наводнение?", "Затопление при паводке."),
            ("Сколько дней есть на уведомление о ДТП?", "Известить страховщика в течение суток."),
        ):
            with self.subTest(question=question):
                policy = policy_with_pages(*["Полис действует. Покрывается град."] * 30, clause)
                priority = _key_conditions(policy, question, "kasko")
                self.assertIn(30, priority)
                hits = _ranked_fragments(policy, question, priority=priority)
                self.assertEqual(hits[30].text, clause)

    def test_publisher_download_checks_title_and_edition(self):
        from policy_analysis.public_rules import alfa_rules
        title = ("ООО «АльфаСтрахование-Жизнь»\nПравила добровольного комплексного медицинского "
                 "страхования и страхования от несчастных случаев и болезней\nРедакция от 30.11.2026")
        self.addCleanup(alfa_rules.cache_clear)
        with patch("policy_analysis.public_rules.httpx.stream") as stream, patch(
            "policy_analysis.public_rules.read_policy_pdf_bytes", return_value=policy_with_pages(title)
        ):
            stream.return_value.__enter__.return_value.iter_bytes.return_value = [b"test"]
            self.assertTrue(alfa_rules("2026-11-30").source_url.startswith("https://aslife.ru/"))
            with self.assertRaises(ValueError):
                alfa_rules("2026-10-19")

    def test_partial_scenario_review_keeps_only_approved_sources(self):
        from policy_analysis.document_questions import answer_document_question
        from types import SimpleNamespace
        policy = policy_with_pages("1. Ущерб от гонок не покрывается.", "2. Не возмещается естественный износ.")
        model = SimpleNamespace(invoke=lambda _: SimpleNamespace(content='{"approved_ids":[2]}'))
        draft = {"excluded": [{"index": 0, "text": "Неподтверждённый вывод."},
                              {"index": 1, "text": "Износились шины. Износ не возмещается."}]}
        with patch("policy_analysis.document_questions._question_draft", return_value=draft):
            result = answer_document_question(policy, "Исключения", model, mode="scenario_set", scenario_kind="excluded")
        self.assertEqual(result["scenario_examples"], [draft["excluded"][1]["text"]])
        self.assertEqual([c["source"]["page"] for c in result["citations"]], [2])
        self.assertIn("[Источник 1]", result["message"])

    def test_failed_examples_show_original_conditions_without_inventing_cases(self):
        from policy_analysis.document_questions import answer_document_question
        policy = policy_with_pages("1. Ущерб от гонок не покрывается.")
        with patch("policy_analysis.document_questions._question_draft", return_value={"excluded": []}):
            result = answer_document_question(policy, "Исключения", None, mode="scenario_set", scenario_kind="excluded")
            self.assertEqual(result["citations"][0]["quote"], "Ущерб от гонок не покрывается.")
            self.assertFalse(result.get("scenario_examples"))
            repeat = answer_document_question(policy, "Исключения", None, mode="scenario_set",
                                               scenario_kind="excluded", previous_scenarios=["Гонки"])
            self.assertFalse(repeat.get("citations"))
            self.assertIn("Предыдущие", repeat["message"])
