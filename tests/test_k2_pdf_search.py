import json
import unittest
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from pypdf import PdfWriter
from pypdf.generic import (
    DecodedStreamObject, DictionaryObject, NameObject,
)

from policy_analysis.clause_references import extract_clause_fragments
from policy_analysis.models import Policy, PolicyPage
from policy_analysis.pdf_ingestion import read_policy_pdf_bytes
from policy_analysis.public_rules import exact_entry
from policy_analysis.registry import (
    RegisteredDocument, document_identity, load_document, matches_rule_edition, rule_reference,
)
from policy_analysis.rule_index import build_index, semantic_search
from policy_analysis.web import search_rules


def document(text, digest="a" * 64):
    pages = (PolicyPage(1, text),)
    return Policy(digest, "rules.pdf", pages, extract_clause_fragments(pages, digest))


def table_pdf():
    writer = PdfWriter()
    page = writer.add_blank_page(400, 400)
    font = DictionaryObject({
        NameObject("/Type"): NameObject("/Font"),
        NameObject("/Subtype"): NameObject("/Type1"),
        NameObject("/BaseFont"): NameObject("/Helvetica"),
    })
    page["/Resources"][NameObject("/Font")] = DictionaryObject({
        NameObject("/F1"): writer._add_object(font),
    })
    # PDF stores the left column first, then the right column.
    commands = [
        f"BT /F1 12 Tf 1 0 0 1 {x} {y} Tm ({value}) Tj ET"
        for x, values in [(20, ["Risk", "Limit", "Exclusion"]), (200, ["Theft", "100000 RUB", "Wear"])]
        for y, value in zip([350, 325, 300], values)
    ]
    stream = DecodedStreamObject()
    stream.set_data("\n".join(commands).encode("ascii"))
    page[NameObject("/Contents")] = writer._add_object(stream)
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


class PdfAndRegistryTests(unittest.TestCase):
    def test_table_rows_keep_labels_values_and_page_in_citations(self):
        policy = read_policy_pdf_bytes(table_pdf(), "table.pdf")
        text = policy.pages[0].text
        self.assertRegex(text, r"Risk +Theft")
        self.assertRegex(text, r"Limit +100000 RUB")
        self.assertRegex(text, r"Exclusion +Wear")
        self.assertTrue(any("100000 RUB" in part.text and "Limit" in part.text
                            for part in policy.clause_fragments))
        for part in policy.clause_fragments:
            self.assertIn(part.text, text)
            self.assertEqual(part.source.page_number, 1)

    def test_article_and_date_are_distinguished(self):
        policy = document("Статья 37. Угон покрывается.\n"
                          "13.05.2025 г. Дата утверждения.\n"
                          "Ст. 38. Франшиза применяется.")
        self.assertEqual([part.source.clause_number for part in policy.clause_fragments],
                         ["37", "38"])
        self.assertIn("13.05.2025", policy.clause_fragments[0].text)

    def test_corpus_edition_and_insurer_names_with_typography(self):
        for ref in (
            "Применяются правила страхования средств наземного транспорта от «29» мая 2025 г.",
            "Применяются правила страхования в редакции от 29.05.2025.",
            "Согласно правилам страхования в редакции 2025-05-29.",
        ):
            with self.subTest(ref=ref):
                policy = document("ПОЛИС КАСКО\nСтраховщик АО «АльфаСтрахование»\n" + ref)
                self.assertEqual(rule_reference(policy), (True, "2025-05-29"))
                entry = exact_entry(policy, "2025-05-29")
                self.assertEqual(entry.insurer, "АльфаСтрахование")
        policy = document(
            "Договор добровольного медицинского страхования\n"
            "Страховщик\nООО «СК СОГАЗ‑ЖИЗНЬ»\n"
            "Применяются правила ДМС от 01.11.2019."
        )
        self.assertEqual(rule_reference(policy), (True, "2019-11-01"))
        self.assertEqual(exact_entry(policy, "2019-11-01").insurer, "СОГАЗ-ЖИЗНЬ")

    def test_wrong_hash_rejects_local_corpus_copy(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "kasko").mkdir()
            data = table_pdf()
            (root / "kasko" / "fixture.pdf").write_bytes(data)
            source = "https://raw.githubusercontent.com/pelixito/chistuliti-insurance/" + "a" * 40 + "/kasko/fixture.pdf"
            entry = RegisteredDocument(
                source=source, insurer="Тест", insurance_type="kasko", kind="rules",
                edition="1", sha256=sha256(data).hexdigest(),
            )
            local = load_document(root, entry, documents_root=root)
            self.assertEqual(local.document_id, entry.sha256)
            self.assertEqual(local.source_url, source)
            with self.assertRaisesRegex(ValueError, "Контрольная сумма"):
                load_document(root, entry.model_copy(update={"sha256": "b" * 64}), documents_root=root)

    def test_attached_rules_use_approval_date_and_company(self):
        policy = document("ПОЛИС КАСКО\nСтраховщик: СПАО «Ингосстрах»\n"
                          "Договор заключен на основании правил страхования от 13 мая 2025 года.")
        rules = document("УТВЕРЖДЕНЫ\nПриказом СПАО «Ингосстрах»\nот «13» мая 2025 г. № 213\n"
                         "СПАО «Ингосстрах»\nПРАВИЛА СТРАХОВАНИЯ ТРАНСПОРТНЫХ СРЕДСТВ")
        self.assertEqual(rule_reference(policy), (True, "2025-05-13"))
        self.assertTrue(matches_rule_edition(rules, "2025-05-13", policy))
        other = document(rules.pages[0].text.replace("Ингосстрах", "Другой"))
        self.assertFalse(matches_rule_edition(other, "2025-05-13", policy))
        self.assertEqual(rule_reference(document("Договор заключен на основании правил страхования.")),
                         (True, None))

    def test_osago_regulator_requires_explicit_reference_number(self):
        policy = document("ПОЛИС ОСАГО\nСтраховщик: АО «Ингосстрах»\n"
                          "В соответствии с Положением Банка России от 1 апреля 2024 года № 837-П.")
        self.assertEqual(rule_reference(policy), (True, "2024-04-01"))
        entry = exact_entry(policy, "2024-04-01")
        self.assertEqual(entry.insurer, "Банк России")
        other = document(policy.pages[0].text.replace("837-П", "838-П"))
        self.assertIsNone(exact_entry(other, "2024-04-01"))

    def test_multiline_policy_title_beats_incidental_risk_mentions(self):
        policy = document("Полис-оферта добровольного страхования\nавтомобиля «Простые правила»\n"
                          "Страховщик в образце ПАО СК «Росгосстрах»\n"
                          "Дополнительная услуга ДМС: 100 000 руб.")
        self.assertEqual(document_identity(policy), ({"kasko"}, {"росгосстрах"}))
        self.assertEqual(document_identity(document("Договор добровольного страхования автомобиля"))[0],
                         {"kasko"})


class CorpusSearchTests(unittest.TestCase):
    def test_combined_filter_and_exact_evidence_through_web(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            facts = "2.1. Угон автомобиля покрывается."
            entries = {}
            for key, insurer, product, kind in (
                ("right", "Ингосстрах", "kasko", "rules"),
                ("other", "СОГАЗ", "kasko", "rules"),
                ("dms", "Ингосстрах", "dms", "rules"),
                ("tariffs", "Ингосстрах", "kasko", "tariffs"),
                ("private", "Ингосстрах", "kasko", "policy"),
            ):
                entries[key] = {"source": key + ".pdf", "insurer": insurer, "insurance_type": product,
                                "kind": kind, "edition": "1"}
            registry = root / "registry.json"
            registry.write_text(json.dumps(entries), encoding="utf-8")
            with patch("policy_analysis.rule_index.load_document", return_value=document(facts)):
                first = build_index(registry, root / "index")
                second = build_index(registry, root / "index")
            self.assertEqual(first, second)
            result, = search_rules(
                {"query": "угон", "insurance_type": "kasko", "insurer": "СПАО «ИНГОССТРАХ»"},
                root / "index",
            )
            self.assertEqual(result["source"]["registry_id"], "right")
            self.assertEqual(result["source"]["insurer"], "Ингосстрах")
            self.assertEqual(result["source"]["page"], 1)
            self.assertEqual(result["source"]["clause_number"], "2.1")
            self.assertIn(result["text"], facts)
            self.assertEqual(semantic_search(root / "index", "угон", insurer="Другая компания"), [])
            tariff, = search_rules(
                {"query": "угон", "insurance_type": "kasko", "insurer": "Ингосстрах",
                 "document_kind": "tariffs"}, root / "index")
            self.assertEqual(tariff["source"]["registry_id"], "tariffs")
