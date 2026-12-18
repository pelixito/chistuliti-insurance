"""Проверка передачи источников в карточку без сети и вызова GigaChat."""

import json
import unittest
from dataclasses import replace
from unittest.mock import patch

from policy_analysis.profile import is_rules_document, profile
from test_agent_audit import Recorder
from test_retrieval import policy_with_pages


class AuditSearchTests(unittest.TestCase):
    def setUp(self):
        search = patch("policy_analysis.profile.ranked_rule_fragments", return_value={})
        self.search = search.start()
        self.addCleanup(search.stop)

    def test_rules_title_across_lines_does_not_create_individual_coverage(self):
        title = "ПРАВИЛА  \nКОМПЛЕКСНОГО СТРАХОВАНИЯ  \nТРАНСПОРТНЫХ СРЕДСТВ"
        document = policy_with_pages("   ", title + "\n(редакция 11.23)",
                                     *(f"{i}. Применяются правила страхования." for i in range(1, 41)))
        self.assertTrue(is_rules_document(document))
        model = Recorder()
        card = profile(document, None, model)
        self.assertEqual(model.requests, [])
        self.assertEqual(card["status"], "ok")
        self.assertEqual(card["fields"], [])
        self.assertIn("правил", card["rules_notice"].lower())
        hint, = card["risks"]
        self.assertIn("полис", hint["value"])
        self.assertIn("программ", hint["value"])
        citation, = hint["citations"]
        self.assertEqual(citation["quote"], title)
        self.assertEqual(citation["source"]["page"], 2)

    def test_policy_mentions_or_contract_sentence_are_not_rules_titles(self):
        for text in ("Полис КАСКО\nПРАВИЛА СТРАХОВАНИЯ ТС",
                     "Правила страхования являются неотъемлемой частью договора.",
                     "Правила страхования\nявляются неотъемлемой частью полиса.",
                     "Правила страхования транспортных средств применяются к настоящему полису.",
                     "Договор страхования. Применяются правила страхования.",
                     "Правила дорожного движения"):
            self.assertFalse(is_rules_document(policy_with_pages(text)), text)
        self.assertTrue(is_rules_document(policy_with_pages(
            "ПРАВИЛА СТРАХОВАНИЯ СРЕДСТВ АВТОТРАНСПОРТА (КАСКО)     2\n1. Общие положения")))

    def test_program_is_checked_even_if_later_pages_are_outside_selected_passages(self):
        pages = [f"{i}. Страховая сумма, объект страхования, страховая премия, франшиза."
                 for i in range(1, 39)]
        rules = policy_with_pages(*pages, "39. Страховые риски определяются выбранной программой.")
        card = profile(policy_with_pages("Полис КАСКО."), rules, Recorder())
        hint, = card["risks"]
        self.assertEqual(hint["citations"][0]["source"]["page"], 39)
        chosen = policy_with_pages(*pages, "39. Программа страхования: «Полное КАСКО».")
        self.assertFalse(profile(chosen, rules, Recorder())["risks"])

    def test_only_bound_rule_fragment_is_used_and_keeps_source(self):
        policy = policy_with_pages("1. КАСКО.")
        quote = "При угоне требуется передать оба комплекта ключей."
        rules = policy_with_pages("1. Введение.", "8. " + quote)
        other = policy_with_pages("9. Угон не покрывается.")
        self.search.return_value = {1: rules.clause_fragments[1], 0: other.clause_fragments[0]}
        risk = {"label": "Обязанности", "value": quote, "citations": [{"index": 1, "quote": quote}]}
        model = Recorder({"risks": [risk]})
        with patch("policy_analysis.profile._ranked_fragments", side_effect=[{}, {}]):
            result = profile(policy, rules, model)
        self.assertTrue(self.search.called)
        for call in self.search.call_args_list:
            self.assertIs(call.args[0], rules)
        texts = [p["text"] for p in model.requests[0]["passages"]]
        self.assertEqual(texts, [policy.pages[0].text, rules.pages[1].text])
        citation, = result["risks"][0]["citations"]
        self.assertEqual(citation["quote"], quote)
        self.assertEqual(citation["source"]["document_kind"], "rules")
        self.assertEqual(citation["source"]["page"], 2)
        self.assertEqual(citation["source"]["clause_number"], "8")

    def test_reviewer_sees_retrieved_exception_even_for_policy_only_draft(self):
        quote = "Защита при угоне."
        policy = policy_with_pages("1. " + quote)
        rules = policy_with_pages("5. Если ключ оставлен в машине, защита не действует.")
        self.search.return_value = {0: rules.clause_fragments[0]}
        field = {"label": "Покрытие", "value": quote, "citations": [{"index": 0, "quote": quote}]}
        model = Recorder({"fields": [field]}, approved=False)
        result = profile(policy, rules, model)
        self.assertEqual(result["status"], "insufficient_evidence")
        self.assertIn(rules.pages[0].text, [p["text"] for p in model.requests[1]["evidence"]])

    def test_unlinked_rules_prompt_references_policy_without_search_or_denial(self):
        policy = policy_with_pages("1. КАСКО.", "6. Применяются Правила страхования редакции 3.")
        card = profile(policy, None, Recorder())
        self.search.assert_not_called()
        self.assertEqual(card["status"], "ok")
        hint, = card["risks"]
        self.assertEqual(hint["label"], "Что уточнить")
        self.assertIn("правил", hint["value"])
        self.assertNotIn("отказ", hint["value"])
        self.assertEqual(hint["citations"][0]["quote"], policy.pages[1].text)
        rules = policy_with_pages("1. Порядок заключения договора.")
        self.assertFalse(profile(policy, rules, Recorder())["risks"])

    def test_program_dependency_is_not_an_exclusion_or_a_selected_option(self):
        rules = policy_with_pages("2. Перечень рисков зависит от выбранной программы страхования.")
        policy = policy_with_pages("1. Полис КАСКО.")
        card = profile(policy, rules, Recorder())
        self.assertEqual(card["fields"], [])
        hint, = card["risks"]
        self.assertEqual(hint["label"], "Что уточнить")
        self.assertIn("программ", hint["value"])
        self.assertEqual(hint["citations"][0]["source"]["document_kind"], "rules")
        selected = policy_with_pages("1. Выбранная программа страхования — «Полное КАСКО».")
        self.assertFalse(profile(selected, rules, Recorder())["risks"])

    def test_appendix_prompt_is_limited_to_coverage_and_can_be_rejected(self):
        policy = policy_with_pages("4. Застрахованные риски указаны в Приложении № 2 к договору.")
        hint, = profile(policy, None, Recorder())["risks"]
        self.assertIn("приложен", hint["value"])
        self.assertEqual(hint["citations"][0]["source"]["clause_number"], "4")
        self.assertFalse(profile(policy, None, Recorder(approved=False))["risks"])
        for text in ("Программа лояльности страховщика.", "Согласие на обработку данных в приложении.",
                     "К этому договору не применяются правила страхования КАСКО.",
                     "Застрахованные риски не зависят от выбранной программы."):
            self.assertFalse(profile(policy_with_pages(text), None, Recorder())["risks"])

class CoverageGapTests(unittest.TestCase):
    setUp = AuditSearchTests.setUp
    policy_quote = "Опция «Стихия» не выбрана."
    rules_quote = "Град покрывается только при выборе опции «Стихия»."
    consequence = "Без опции «Стихия» повреждение от града не входит в выбранное покрытие."
    action = "Уточните у страховщика, можно ли подключить опцию «Стихия»."

    def gap(self, policy_index=0, rules_index=1):
        return {
            "consequence": self.consequence,
            "next_step": self.action,
            "policy": {"index": policy_index, "quote": self.policy_quote},
            "rules": {"index": rules_index, "quote": self.rules_quote},
        }

    def test_exact_rule_reference_survives_a_busy_profile_and_reaches_review(self):
        body = tuple(f"{i}. Страховая сумма, объект страхования, страховая премия, франшиза."
                     for i in range(2, 44))
        rule = "57.2. Расходы возмещаются по согласованию."
        rules = policy_with_pages(*body, "57.20. Другое условие.", rule)
        for wording in ("п.57.2 Правил", "пункту 57.2.\nПравил страхования"):
            reference = "62. Согласно " + wording + " действуют условия программы."
            policy = policy_with_pages("1. Полис ДМС.", *body, reference)
            model = Recorder({"fields": [{"label": "Вид страхования", "value": "ДМС",
                                         "citations": [{"index": 0, "quote": "Полис ДМС."}]}]})
            profile(policy, rules, model)
            for items in (model.requests[0]["passages"], model.requests[1]["evidence"]):
                passages = {(item["kind"], item["text"]) for item in items}
                self.assertIn(("policy", policy.clause_fragments[-1].text), passages)
                self.assertIn(("rules", rule), passages)
                self.assertEqual([p.get("clause_number") for p in items if p["text"] == rule], ["57.2"])
                self.assertNotIn(("rules", "57.20. Другое условие."), passages)

    def test_ambiguous_or_internal_reference_does_not_prioritize_a_rule(self):
        body = tuple(f"{i}. Исключения, франшиза, лимиты, срок уведомления." for i in range(2, 44))
        for reference, numbers in (("п. 57.2 договора", ("57.2",)),
                                   ("п. 57.2 Правил", ("57.20",)),
                                   ("п. 57.2 Правил", ("57.2", "57.2"))):
            policy = policy_with_pages("1. Полис КАСКО. См. " + reference)
            rules = policy_with_pages(*body, *(f"{n}. Маркер {i}." for i, n in enumerate(numbers)))
            model = Recorder()
            profile(policy, rules, model)
            self.assertFalse(any("Маркер" in p["text"] for p in model.requests[0]["passages"]))

    def test_long_rule_point_is_kept_whole_without_its_inline_references(self):
        from policy_analysis.profile import _referenced_fragments
        policy = policy_with_pages("1. КАСКО согласно п. 8.2 Правил.")
        rules = policy_with_pages("п.8.2 настоящих Правил.", "8.2. " + "Условие действует. " * 70,
                                  "п.8.2 настоящих Правил, включая оговорку.")
        chosen = _referenced_fragments(policy, rules)
        self.assertGreater(len(rules.clause_fragments), 3)
        self.assertEqual(list(chosen["rules"].values()), list(rules.clause_fragments[1:-1]))
        self.assertEqual(list(chosen["policy"].values()), list(policy.clause_fragments))
        for texts in (("п.8.2 настоящих Правил.",), ("8.2. Первый.", "8.2. Второй."),
                      ("8.2. " + "Условие действует. " * 500,)):
            self.assertEqual(_referenced_fragments(policy, policy_with_pages(*texts)),
                             {"policy": {}, "rules": {}})

    def test_pairs_can_use_reserve_without_partial_rule_or_extra_context(self):
        from policy_analysis.profile import _referenced_fragments
        policy = policy_with_pages(*(f"{i}. КАСКО по п. {i}.1 Правил. " + "Текст " * 105
                                     for i in range(1, 16)))
        rules = policy_with_pages(*(f"{i}.1. " + "Строка " * 100 for i in range(1, 16)))
        chosen = _referenced_fragments(policy, rules)
        self.assertGreaterEqual(len(chosen["rules"]), 10)
        self.assertEqual(set(chosen["rules"]), set(chosen["policy"]))
        for group in chosen.values():
            self.assertLessEqual(sum(len(f.text) for f in group.values()), 8000)
        model = Recorder()
        profile(policy, rules, model)
        for kind in chosen:
            texts = {p["text"] for p in model.requests[0]["passages"] if p["kind"] == kind}
            self.assertTrue(all(f.text in texts for f in chosen[kind].values()))

    def test_unrelated_named_option_or_clause_is_not_a_gap_even_when_approved(self):
        for number, name, accepted in (("8.2", "Стихия", True), ("8.20", "Стихия", False),
                                       ("8.2", "Стекло", False)):
            with self.subTest(number=number, name=name):
                gap = self.gap()
                gap["policy"]["quote"] = "По п. 8.2 Правил опция «Стихия» не выбрана."
                gap["rules"]["quote"] = self.rules_quote.replace("Стихия", name)
                policy = policy_with_pages("1. КАСКО. " + gap["policy"]["quote"])
                rules = policy_with_pages(number + ". " + gap["rules"]["quote"])
                card = profile(policy, rules, Recorder({"coverage_gaps": [gap]}))
                self.assertEqual(any(row["label"] == "Пробел покрытия" for row in card["risks"]), accepted)

    def test_analyze_returns_one_gap_with_both_sources_and_action(self):
        from policy_analysis.analysis import analyze

        policy = policy_with_pages("1. КАСКО. " + self.policy_quote)
        rules = replace(policy_with_pages("8. " + self.rules_quote),
                        document_id="b" * 64, source_url="https://example.test/rules.pdf")
        gap = self.gap()
        model = Recorder({"coverage_gaps": [gap, {**gap, "next_step": "Запросите условия опции."}]})
        with (
            patch("policy_analysis.analysis.read_uploaded_policy", return_value=policy),
            patch("policy_analysis.analysis.read_linked_rules", return_value=rules),
        ):
            card = analyze({"mode": "profile"}, lambda: model)

        self.assertEqual(card["audit_status"], "paired")
        row, = card["risks"]
        self.assertEqual(row["label"], "Пробел покрытия")
        self.assertEqual(row["value"], f"{self.consequence} {self.action}")
        self.assertEqual(len(model.requests), 2)
        self.assertEqual(
            [(c["source"]["document_kind"], c["source"]["page"], c["source"]["clause_number"], c["quote"])
             for c in row["citations"]],
            [("policy", 1, "1", self.policy_quote), ("rules", 1, "8", self.rules_quote)],
        )
        self.assertEqual(row["citations"][1]["source"]["pdf_url"], rules.source_url)
        self.assertNotIn("pdf_url", row["citations"][0]["source"])

    def test_gap_requires_an_exact_quote_at_each_correct_index_from_bound_documents(self):
        policy = policy_with_pages("1. КАСКО. " + self.policy_quote)
        rules = policy_with_pages("8. " + self.rules_quote)
        for document, linked, candidate in (
            (policy, None, self.gap()),
            (policy_with_pages("1. КАСКО."), rules, self.gap()),
            (policy, rules, self.gap(policy_index=1, rules_index=0)),
            (policy, rules, self.gap(rules_index=99)),
            (policy_with_pages("1. КАСКО. " + self.policy_quote, "2. Действует полис."),
             rules, self.gap(policy_index=1, rules_index=2)),
            (policy, rules, {**self.gap(), "consequence": "Компенсация составит 50%."}),
        ):
            with self.subTest(candidate=candidate, linked=linked is not None):
                model = Recorder({"coverage_gaps": [candidate]})
                self.assertFalse(profile(document, linked, model)["risks"])
                self.assertEqual(len(model.requests), 1)

    def test_override_prevents_gap_even_if_reviewer_approves_and_draft_repeats_exclusion(self):
        rules = policy_with_pages("8. " + self.rules_quote)
        gap = self.gap(rules_index=2)
        repeated = {"label": "Исключения", "value": self.consequence, "citations": [gap["policy"]]}
        for condition, expected in (
            ("Град покрывается без опции «Стихия».", "Что уточнить"),
            ("В отступление от пункта 8 правил град входит в покрытие.", "Что уточнить"),
            ("Град покрывается без опции «Стекло».", "Пробел покрытия"),
            ("Без опции «Стихия» град не покрывается.", "Пробел покрытия"),
            ("Град не покрывается без опции «Стихия».", "Пробел покрытия"),
            ("В отступление от пункта 8.1 правил согласован ремонт.", "Пробел покрытия"),
        ):
            with self.subTest(condition=condition):
                override = "2. Особые условия. " + condition
                policy = policy_with_pages("1. КАСКО. " + self.policy_quote, override)
                model = Recorder({"coverage_gaps": [gap], "risks": [repeated]})
                row, = profile(policy, rules, model)["risks"]
                self.assertEqual(row["label"], expected)
                if expected == "Что уточнить":
                    self.assertEqual(row["citations"][2]["quote"], override)
                    self.assertNotIn(self.consequence, row["value"])

    def test_no_second_hint_when_exclusion_also_cites_override(self):
        condition = "2. Град покрывается без опции «Стихия»."
        policy = policy_with_pages("1. КАСКО. " + self.policy_quote, condition)
        gap = self.gap(rules_index=2)
        exclusion = {"label": "Исключения", "value": self.consequence,
                     "citations": [gap["policy"], {"index": 1, "quote": condition}]}
        model = Recorder({"coverage_gaps": [gap], "risks": [exclusion]})
        row, = profile(policy, policy_with_pages("8. " + self.rules_quote), model)["risks"]
        self.assertEqual(row["label"], "Что уточнить")
        self.assertEqual(len(row["citations"]), 3)

    def test_silence_or_selected_option_cannot_prove_gap_even_when_approved(self):
        for quote in ("Период действия полиса составляет один год.", "Опция «Стихия» выбрана."):
            policy = policy_with_pages("1. КАСКО. " + quote)
            gap = self.gap()
            gap["policy"]["quote"] = quote
            rules = policy_with_pages("8. " + self.rules_quote)
            self.assertFalse(profile(policy, rules, Recorder({"coverage_gaps": [gap]}))["risks"])

    def test_option_status_must_be_explicit_and_unconditional(self):
        rules = policy_with_pages("8. " + self.rules_quote)
        for text, quote in (
            ("Опция «Стихия» выбрана без франшизы.", None),
            ("Опция «Стихия» подключена. Эвакуация не включена.", None),
            ("Страхователь не отказался от опции «Стихия».", "отказался от опции «Стихия»"),
            ("Опция «Стихия» без ограничений.", None),
            ("Опция «Стихия» не выбрана?", "Опция «Стихия» не выбрана"),
            ("Франшиза не установлена.", None),
            ("Если опция «Стихия» не выбрана, сообщите об этом.", "опция «Стихия» не выбрана"),
            ("В случае если опция «Стихия» не выбрана, град исключён.", None),
        ):
            with self.subTest(text=text):
                policy = policy_with_pages("1. КАСКО. " + text)
                gap = self.gap()
                gap["policy"]["quote"] = quote or text
                self.assertFalse(profile(policy, rules, Recorder({"coverage_gaps": [gap]}))["risks"])

    def test_gap_cannot_repurpose_clause_number_predict_outcome_or_change_option(self):
        policy = policy_with_pages("1. КАСКО. " + self.policy_quote)
        rules = policy_with_pages("8. " + self.rules_quote)
        for value in ("Выплата составит 8%.", "Ущерб уменьшится на 8 процентов.",
                      "Страховщик точно откажет.", "Выплата гарантирована.", "Нужна опция «Стекло»."):
            with self.subTest(value=value):
                gap = {**self.gap(), "consequence": value}
                gap["rules"]["quote"] = "8. " + self.rules_quote
                self.assertFalse(profile(policy, rules, Recorder({"coverage_gaps": [gap]}))["risks"])

    def test_supported_percentage_and_explicit_decline_are_preserved(self):
        quote = "Страхователь отказался от опции «Стихия»."
        limit = "Компенсация до 8 % доступна только с опцией «Стихия»."
        gap = self.gap()
        gap["policy"]["quote"] = quote
        gap["rules"]["quote"] = limit
        gap["consequence"] = "Компенсация до 8% по этой опции недоступна."
        card = profile(policy_with_pages("1. КАСКО. " + quote), policy_with_pages("8. " + limit),
                       Recorder({"coverage_gaps": [gap]}))
        self.assertEqual(card["risks"][0]["label"], "Пробел покрытия")

    def test_explicit_disabled_status_is_a_limitation(self):
        gap = self.gap()
        gap["policy"]["quote"] = "Опция «Стихия» отключена."
        policy = policy_with_pages("1. КАСКО. " + gap["policy"]["quote"])
        rules = policy_with_pages("8. " + self.rules_quote)
        card = profile(policy, rules, Recorder({"coverage_gaps": [gap]}))
        self.assertEqual([r["label"] for r in card["risks"]], ["Пробел покрытия"])

    def test_late_individual_override_is_visible_to_reviewer_who_can_reject_gap(self):
        override = "41. Особые условия. Повреждение от града покрывается и без опции «Стихия»."
        policy = policy_with_pages(
            "1. КАСКО. " + self.policy_quote,
            *(f"{i}. Страховая сумма, объект страхования, страховая премия, франшиза." for i in range(2, 41)),
            override,
        )
        rules = policy_with_pages("8. " + self.rules_quote)
        self.search.return_value = {0: rules.clause_fragments[0]}
        model = Recorder(approved=False)

        def respond(messages):
            if not model.requests:
                payload = json.loads(messages[-1].content)
                rule_index, = (p["index"] for p in payload["passages"] if p["kind"] == "rules")
                model.draft = {"coverage_gaps": [self.gap(rules_index=rule_index)]}
            return record(messages)

        record = model.invoke
        with patch("policy_analysis.profile._ranked_fragments", side_effect=[{}, {}]):
            with patch.object(model, "invoke", side_effect=respond):
                card = profile(policy, rules, model)
        self.assertFalse(card["risks"])
        self.assertIn(override, [p["text"] for p in model.requests[1]["evidence"]])
