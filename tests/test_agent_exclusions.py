"""Проверки извлечения исключений на вымышленных документах."""
import unittest
from dataclasses import replace

from policy_analysis.agent.exclusions import extract_exclusions
from test_retrieval import policy_with_pages


class Exclusions(unittest.TestCase):
    def test_analysis_keeps_primary_exclusions_and_only_adds_verified_rules_in_audit(self):
        from unittest.mock import patch
        from policy_analysis.analysis import analyze
        policy = policy_with_pages("1. Полис КАСКО.", "2. Не возмещаются повреждения при гонках.")
        rules = policy_with_pages("3. Не возмещаются повреждения при буксировке.")
        for baseline in (True, False):
            with patch("policy_analysis.analysis.read_uploaded_policy", return_value=policy), patch(
                    "policy_analysis.analysis.read_linked_rules", return_value=rules), patch(
                    "policy_analysis.analysis.profile", return_value={"status": "ok", "risks": []}), patch(
                    "policy_analysis.analysis.lookup_link", return_value=None):
                result = analyze({"mode": "profile"}, lambda: None, policy_only=baseline)
            items = result["exclusions"]
            self.assertEqual(len(items), 1 if baseline else 2)
            self.assert_grounded(items, policy, rules)

    def assert_grounded(self, rows, policy, rules=None):
        for row in rows:
            self.assertTrue(row["text"])
            self.assertTrue(row["citations"])
            self.assertEqual(row["citations"][0]["role"], "basis")
            for c in row["citations"]:
                src = c["source"]
                doc = {"policy": policy, "rules": rules}[src["document_kind"]]
                self.assertEqual(src["document_id"], doc.document_id)
                self.assertEqual(src["source_file"], doc.source)
                self.assertIn(c["quote"], doc.pages[src["page"] - 1].text)

    def test_common_exclusion_phrasings_keep_exceptions_and_real_evidence(self):
        policy = policy_with_pages("1. Страховщик не возмещает ущерб из-за износа.",
                                   "2. Страхование не распространяется на перевозку грузов, кроме личных вещей.",
                                   "3. Из страхового покрытия исключаются гонки.",
                                   "4. Страховым случаем не является поломка двигателя.",
                                   "5. Действие скидки не распространяется на новый договор.",
                                   "6. Из покрытия могут исключаться повреждения крыши.")
        rows = extract_exclusions(policy)
        self.assertEqual(len(rows), 4)
        self.assertIn("кроме личных вещей", rows[1]["text"])
        self.assert_grounded(rows, policy)

    def test_missing_rules_audit_can_explain_next_step_without_model(self):
        from unittest.mock import patch
        from policy_analysis.analysis import analyze
        policy = policy_with_pages("1. Полис КАСКО.", "2. Страховой риск «Град» не выбран.")
        with patch("policy_analysis.analysis.read_uploaded_policy", return_value=policy), patch(
                "policy_analysis.analysis.read_linked_rules", return_value=None):
            result = analyze({"mode": "profile", "audit_view": True}, lambda: self.fail("Модель не нужна"))
        self.assertEqual(result["audit_status"], "missing_rules")
        self.assertEqual(result["risks"][0]["label"], "Пробел покрытия")
        self.assert_grounded([{"text": row["value"], "citations": row["citations"]} for row in result["risks"]], policy)

    def test_explicit_and_reference_only(self):
        item = "5.1. Не возмещаются повреждения при гонках, кроме тренировок."
        policy = policy_with_pages(item, "5.2. Не являются страховыми случаями события, указанные в п.4 Правил.",
                                   "5.3. Срок выплаты не включает выходные дни.",
                                   "5.4. Страховщик не вправе отказать в выплате.",
                                   "5.5. Не подлежат возмещению убытки, предусмотренные п.3.1 Правил.",
                                   "5.6. Если договором предусмотрено, риск может быть исключён.")
        rows = extract_exclusions(policy)
        self.assertEqual(len(rows), 1)
        self.assertIn("кроме тренировок", rows[0]["text"])
        self.assert_grounded(rows, policy)

    def test_numbered_lists_across_pages_and_nested_condition(self):
        head = "7.4. Не относятся к страховому риску по обяза-\nтельному страхованию случаи:"
        policy = policy_with_pages(head + "\n7.4.1. Морального вреда.",
                                   "7.4.2. Повреждения следующих вещей:\n7.4.2.1. Зеркал, если нет иных повреждений.\n"
                                   "7.5. Покрывается повреждение кузова.")
        rows = extract_exclusions(policy)
        self.assertEqual(len(rows), 2)
        self.assertEqual([c["source"]["clause_number"] for c in rows[-1]["citations"]], ["7.4", "7.4.2", "7.4.2.1"])
        self.assertIn("если нет иных повреждений", rows[-1]["text"])
        self.assert_grounded(rows, policy)

    def test_separate_items_and_preserve_layout(self):
        head = "6. Не являются страховыми случаями:"
        policy = policy_with_pages(head + "\nа) повреждения фар при перевозке;\nб) ДТП с одним участником;\n"
                                   "в) иные события, перечисленные в п.4 Правил.")
        rules = replace(policy_with_pages("9. Программа ДМС не включает следующие медицинские услуги:\n"
                                           "\uf02d услуги массажа, кроме лечебного;\n\uf02d диагностика без направления."),
                        source="rules.pdf")
        rows = extract_exclusions(policy, rules)
        self.assertEqual(len(rows), 4)
        self.assertEqual(extract_exclusions(policy), rows[:2])
        self.assertIn("одним участником", rows[1]["text"])
        self.assertNotIn("фар", rows[1]["text"])
        self.assertIn("кроме лечебного", rows[2]["text"])
        self.assertEqual(len(set(x["id"] for x in rows)), 4)
        self.assert_grounded(rows, policy, rules)

    def test_no_private_or_incomplete_item_and_no_duplicates(self):
        policy = policy_with_pages("1. Град не покрывается.\n2. Град не покрывается.",
                                   "3. Не возмещаются убытки, если телефон 8 900 000 00 00 недоступен.",
                                   "4. Не возмещаются убытки, если")
        rows = extract_exclusions(policy)
        self.assertEqual(len(rows), 1)
        self.assertIn("Град", rows[0]["text"])

    def test_inline_intro_in_middle_of_clause(self):
        policy = policy_with_pages("1. Риски договора — повреждения. Не является страховым случаем убыток, вызванный:\n"
                                   "- интенсивным износом;\n- повреждением при погрузке.\n"
                                   "Срок уведомления составляет двое суток.")
        rows = extract_exclusions(policy)
        self.assertEqual(len(rows), 2)
        self.assertNotIn("Срок уведомления", rows[-1]["text"])
        self.assert_grounded(rows, policy)

    def test_suppress_unresolved_reference_and_missing_context(self):
        policy = policy_with_pages("7. Указанные события в остальных случаях не являются страховыми случаями.",
                                   "8. Программа ДМС не включает следующие медицинские услуги:\n"
                                   "- услуги, указанные в разделе 2 Правил.")
        self.assertFalse(extract_exclusions(policy))

    def test_no_parent_inheritance_between_documents(self):
        policy = policy_with_pages("3.3. Не являются страховыми случаями:")
        rules = policy_with_pages("3.3.1. Повреждение имущества.")
        self.assertFalse(extract_exclusions(policy, rules))

    def test_long_list_reconstructs_item_across_fragments(self):
        part = "Услуги диагностики и лечения заболеваний " * 22
        policy = policy_with_pages("6. Программа ДМС не включает следующие медицинские услуги:\n"
                                   "- " + part + "по месту пребывания;\n- тестирование при госпитализации.")
        rows = extract_exclusions(policy)
        self.assertEqual(len(rows), 2)
        self.assertIn("по месту пребывания", rows[0]["text"])
        self.assert_grounded(rows, policy)

    def test_following_standalone_exclusion_stays_separate(self):
        policy = policy_with_pages("1. Не являются страховыми случаями:\n- пожар при гонках;\n- урон при погрузке.\n"
                                   "Срок уведомления один день. Не возмещается упущенная выгода.")
        rows = extract_exclusions(policy)
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[-1]["text"], "Не возмещается упущенная выгода.")
        self.assert_grounded(rows, policy)
