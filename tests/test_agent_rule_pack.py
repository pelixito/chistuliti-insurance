"""Локальная привязка без сети. PDF и ответы модели в тесте вымышлены."""

import csv
import io
import unittest
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

from policy_analysis.analysis import analyze, read_linked_rules
from policy_analysis.profile import is_rules_document
from test_agent_audit import Recorder
from test_retrieval import policy_with_pages


def table(rows):
    stream = io.StringIO(newline="")
    csv.writer(stream, delimiter=";").writerows(rows)
    return stream.getvalue().encode("utf-8-sig")


class RulePackTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.pack = self.root / "source.zip"
        self.data = b"trusted rules"
        self.digest = sha256(self.data).hexdigest()
        self.quote = "Опция «Стихия» не выбрана."
        self.limit = "Град покрывается только при выборе опции «Стихия»."
        self.policy = policy_with_pages(
            "1. Полис КАСКО. Ущерб и угон. " + self.quote + " Применяются правила страхования.")
        self.rules = replace(policy_with_pages("8. " + self.limit),
                             document_id=self.digest, source="weather.pdf")
        self.enterContext(patch("policy_analysis.analysis.registered_rules",
                                side_effect=AssertionError("Внешний подбор не требуется")))

    def install(self, product="КАСКО", status="Проверено", duplicate=False, copies=()):
        from checks.import_rule_pack import install
        rows = [["ID", "Вид", "Статус", "Происхождение", "SHA-256 договора",
                 "Внешние документы • пути внутри пакета"],
                ["doc", product, status, "Из исходного архива", self.policy.document_id,
                 "rules/weather.pdf"]]
        if duplicate:
            rows.append(rows[1])
        with ZipFile(self.pack, "w") as archive:
            archive.writestr("Реестр-150.csv", table(rows))
            archive.writestr("rules.csv", table([["Файл", "SHA-256", "ID исходных документов"],
                                                 ["weather.pdf", self.digest, "doc"]]))
            archive.writestr("rules/weather.pdf", self.data)
        self.enterContext(patch("policy_analysis.agent.rule_pack.ROOT", self.root))
        install(self.pack, self.root, copies)

    def test_profile_links_by_bytes_and_compares_two_sources(self):
        self.install()
        gap = {"policy": {"index": 0, "quote": self.quote}, "rules": {"index": 1, "quote": self.limit},
               "consequence": "Без «Стихии» ущерб от града исключён.", "next_step": "Уточните цену опции."}
        model = Recorder({"coverage_gaps": [gap]})
        with patch("policy_analysis.analysis.read_uploaded_policy", return_value=self.policy), patch(
            "policy_analysis.agent.rule_pack.read_policy_pdf_bytes", return_value=self.rules
        ) as parse:
            card = analyze({"mode": "profile"}, lambda: model)
        parse.assert_called_once_with(self.data, "weather.pdf")
        row, = card["risks"]
        self.assertEqual(row["label"], "Пробел покрытия")
        self.assertEqual([c["source"]["document_id"] for c in row["citations"]],
                         [self.policy.document_id, self.digest])
        self.assertIn("weather.pdf", card["rules_notice"])
        self.assertTrue(is_rules_document(self.rules))

    def test_attachment_uses_approved_copy_and_never_falls_back_to_auto(self):
        alternate = replace(self.rules, document_id="c" * 64, source="full.pdf")
        self.install(copies=["weather.pdf=" + alternate.document_id])
        with patch("policy_analysis.analysis.read_uploaded_policy", return_value=alternate) as read:
            self.assertIs(read_linked_rules(self.policy, {"rules_document": {}}), alternate)
            read.return_value = replace(alternate, document_id="f" * 64)
            self.assertIsNone(read_linked_rules(self.policy, {"rules_document": {}}))
        self.assertIsNone(read_linked_rules(replace(self.policy, document_id="e" * 64), {}))

    def test_registered_product_and_multiple_products_cannot_be_overridden(self):
        self.install()
        for title in ("Полис ОСАГО", "Полис КАСКО и ДМС", "Полис ДМС"):
            self.assertIsNone(read_linked_rules(policy_with_pages(title), {}))

    def test_unconfirmed_edition_is_not_selected(self):
        self.install(status="Нужна дата")
        self.assertIsNone(read_linked_rules(self.policy, {}))

    def test_import_rejects_duplicate_and_invalid_hash(self):
        with self.assertRaises(ValueError):
            self.install(duplicate=True)
        self.data = b"not the approved bytes"
        with self.assertRaises(ValueError):
            self.install()

    def test_tampered_copy_is_not_parsed(self):
        self.install()
        (self.root / (self.digest + ".pdf")).write_bytes(b"other document")
        with patch("policy_analysis.agent.rule_pack.read_policy_pdf_bytes") as parse:
            self.assertIsNone(read_linked_rules(self.policy, {}))
            parse.assert_not_called()

    def test_verified_link_applies_to_event_without_parsed_edition(self):
        self.install()
        with patch("policy_analysis.analysis.read_uploaded_policy", return_value=self.policy), patch(
            "policy_analysis.agent.rule_pack.read_policy_pdf_bytes", return_value=self.rules
        ), patch("policy_analysis.analysis.select_policy_clauses", return_value=[]) as select:
            analyze({"facts": "Град повредил капот.", "event_id": "hail"}, Recorder)
        self.assertIs(select.call_args_list[0].kwargs["linked_rules"], self.rules)
        self.assertIs(select.call_args_list[1].args[0], self.rules)

    def test_exact_lookup_supports_medical_and_liability_policies(self):
        for product in ("ДМС", "ОСАГО"):
            with self.subTest(product=product):
                self.policy = policy_with_pages("Полис " + product)
                self.install(product=product)
                with patch("policy_analysis.analysis.read_uploaded_policy", return_value=self.rules):
                    self.assertIs(read_linked_rules(self.policy, {"rules_document": {}}), self.rules)
