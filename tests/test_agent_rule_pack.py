"""Локальная привязка без сети. PDF и ответы модели в тесте вымышлены."""

import csv
import io
import json
import unittest
from dataclasses import replace
from hashlib import sha256
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from types import SimpleNamespace
from unittest.mock import patch
from zipfile import ZipFile

from policy_analysis.analysis import analyze, read_linked_rules
from policy_analysis.profile import is_rules_document
from policy_analysis.web import make_server
from test_agent_audit import Recorder
from test_retrieval import policy_with_pages


def table(rows):
    stream = io.StringIO(newline="")
    csv.writer(stream, delimiter=";").writerows(rows)
    return stream.getvalue().encode("utf-8-sig")


class RulePackTests(unittest.TestCase):
    reference = "Правил страхования транспорта № 72.1 от 27.11.2024"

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
            archive.writestr(product + "-50.csv", table([
                ["ID полиса", "Файл в rules", "Статус", "Страховщик и продукт", "Точная цитата о правилах"],
                ["doc", "weather.pdf", status, "АО «Пример» • Авто", self.reference],
            ]))
        self.enterContext(patch("policy_analysis.agent.rule_pack.ROOT", self.root))
        install(self.pack, self.root, copies)

    def test_new_policy_needs_exact_positive_reference_and_one_insurer(self):
        self.install()
        text = "Полис КАСКО\nСтраховщик: АО «Пример»\nДоговор заключён на условиях " + self.reference
        other = replace(policy_with_pages(text.replace("№ 72", "№\n72")), document_id="d" * 64)
        with patch("policy_analysis.analysis.read_uploaded_policy", return_value=self.rules):
            self.assertIs(read_linked_rules(other, {"rules_document": {}}), self.rules)
            for value in (text.replace("Пример", "Чужой"), text.replace("72.1", "72.10"),
                          text.replace("2024", "2025"), text.replace("на условиях", "не на условиях"),
                          text.replace("Договор", "Если договор") + ", укажите это.",
                          text + " не действует.",
                          text + "\nПрименяются правила страхования в редакции 5.",
                          text + "\nСтраховщик: АО «Другой»", text.replace("КАСКО", "ДМС"),
                          text + "\nДоговор заключён на условиях Правил страхования № 2 от 10.01.2020"):
                with self.subTest(value=value):
                    policy = replace(policy_with_pages(value), document_id="e" * 64)
                    self.assertIsNone(read_linked_rules(policy, {"rules_document": {}}))

    def test_import_preserves_exact_registry_match_for_another_policy(self):
        self.install()
        other = replace(self.policy, document_id="d" * 64)
        with patch("policy_analysis.analysis.read_uploaded_policy", return_value=self.rules), patch(
            "policy_analysis.analysis.rule_reference", return_value=(True, "72.1")
        ), patch("policy_analysis.analysis.exact_entry", return_value=SimpleNamespace(sha256=self.digest)):
            self.assertIs(read_linked_rules(other, {"rules_document": {}}), self.rules)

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
        url = f"/api/verified-rules/{self.digest}.pdf"
        self.assertEqual(card["public_rules"], {"name": "weather.pdf", "pdf_url": url})
        self.assertEqual(row["citations"][1]["source"]["pdf_url"], url)
        self.assertNotIn("pdf_url", row["citations"][0]["source"])
        self.assertTrue(is_rules_document(self.rules))

    def test_only_logged_in_users_can_open_active_intact_rules(self):
        self.install()
        server = self.enterContext(make_server(0, database_path=self.root / "account.sqlite"))
        self.enterContext(patch.object(server.RequestHandlerClass, "log_message"))
        thread = Thread(target=server.serve_forever)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        connection = HTTPConnection("127.0.0.1", server.server_port, timeout=5)
        self.addCleanup(connection.close)
        path = f"/api/verified-rules/{self.digest}.pdf"
        connection.request("GET", path)
        self.assertEqual(connection.getresponse().status, 401)
        connection.request("POST", "/api/register", json.dumps({"login": "test-pack", "password": "for-test-only"}),
                           {"Content-Type": "application/json"})
        response = connection.getresponse()
        self.assertEqual(response.status, 200)
        headers = {"Cookie": response.getheader("Set-Cookie").split(";")[0]}
        connection.request("GET", path, headers=headers)
        response = connection.getresponse()
        self.assertEqual(response.getheader("Content-Type"), "application/pdf")
        self.assertEqual(response.read(), self.data)
        (self.root / (self.digest + ".pdf")).write_bytes(b"edited")
        for target in (path, "/api/verified-rules/links.json", "/api/verified-rules/" + "f" * 64 + ".pdf"):
            connection.request("GET", target, headers=headers)
            self.assertEqual(connection.getresponse().status, 404)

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
        linked = select.call_args_list[0].kwargs["linked_rules"]
        self.assertEqual(linked.document_id, self.digest)
        self.assertIs(select.call_args_list[1].args[0], linked)

    def test_exact_lookup_supports_medical_and_liability_policies(self):
        for product in ("ДМС", "ОСАГО"):
            with self.subTest(product=product):
                self.policy = policy_with_pages("Полис " + product)
                self.install(product=product)
                with patch("policy_analysis.analysis.read_uploaded_policy", return_value=self.rules):
                    self.assertIs(read_linked_rules(self.policy, {"rules_document": {}}), self.rules)
