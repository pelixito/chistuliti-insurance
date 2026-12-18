import base64
import json
import unittest
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock, patch
from zipfile import ZipFile

from pypdf import PdfReader

from policy_analysis.analysis import RequestError
from policy_analysis.contracts import _font_path, contract_request, parse_review


class ContractTests(unittest.TestCase):
    def setUp(self):
        self.blocks = [
            {"align": "center", "runs": [{"text": "Договор № 12", "bold": True, "size": 18}]},
            {"runs": [{"text": "Оплата < 100 ₽ & НДС", "font": "Arial", "italic": True,
                       "underline": True, "color": "#006600"}]},
        ]
        self.factory = Mock()
        self.issue = {"quote": "Оплата", "title": "Срок", "risk": "Нет даты", "advice": "Укажите срок"}

    def convert(self, action):
        result = contract_request({"action": action, "blocks": self.blocks}, self.factory)
        self.factory.assert_not_called()
        return base64.b64decode(result["data"])

    def upload(self, content, extension="docx"):
        return contract_request({"action": "import", "filename": "Договор." + extension,
                                 "data": base64.b64encode(content).decode()}, self.factory)["blocks"]

    def test_word_round_trip(self):
        blocks = self.upload(self.convert("docx"))
        for expected, actual in zip(self.blocks, blocks, strict=True):
            self.assertEqual(expected.get("align", "left"), actual["align"])
            for key, value in expected["runs"][0].items():
                self.assertEqual(value, actual["runs"][0][key])

    @patch("policy_analysis.contracts.os", SimpleNamespace(name="posix"))
    def test_linux_font_directories(self):
        for available in ({"liberation2", "liberation"}, {"liberation"}):
            with self.subTest(available=available), patch("pathlib.Path.is_file", autospec=True,
                    side_effect=lambda path: path.parent.name in available):
                font = _font_path("Arial", 2)
                self.assertEqual(font.parent.name, "liberation2" if "liberation2" in available else "liberation")
                self.assertEqual(font.name, "LiberationSans-Italic.ttf")

    def test_pdf_a4_multiple_pages(self):
        self.blocks *= 35
        data = self.convert("pdf")
        pdf = PdfReader(BytesIO(data))
        self.assertGreater(len(pdf.pages), 1)
        self.assertAlmostEqual(float(pdf.pages[0].mediabox.width), 595.28, places=1)
        text = "\n".join(page.extract_text() for page in pdf.pages)
        self.assertEqual(text.count("Договор № 12"), 35)
        self.assertIn("Оплата < 100 ₽ & НДС", text)
        self.assertEqual(self.upload(data, "pdf")[0]["runs"][0]["text"], "Договор № 12")

    def test_reject_bad_word(self):
        stream = BytesIO()
        with ZipFile(stream, "w") as archive:
            archive.writestr("word/document.xml", '<!DOCTYPE x [<!ENTITY x "test">]><x>&x;</x>')
        for data in (b"other", stream.getvalue()):
            with self.assertRaises(RequestError):
                self.upload(data)

    def test_reject_invalid_formatting(self):
        self.blocks[0]["runs"][0]["color"] = '<a href="x">'
        with self.assertRaises(RequestError):
            self.convert("pdf")

    def check_review(self, *issues):
        reply = json.dumps({"issues": issues, "replacement": "Подмена"})
        self.factory.return_value.invoke.return_value = SimpleNamespace(content=reply)
        return contract_request({"action": "review", "text": "Оплата за услуги"}, self.factory)

    def test_only_anchored_and_general_advice(self):
        general = dict(self.issue, quote="")
        self.assertEqual(self.check_review(self.issue, general), {"issues": [self.issue, general]})
        messages, = self.factory.return_value.invoke.call_args.args
        self.assertEqual([m.role for m in messages], ["system", "user"])
        self.assertEqual(messages[1].content, "Оплата за услуги")

    def test_reject_invented_quote(self):
        with self.assertRaises(RequestError):
            self.check_review(dict(self.issue, quote="Предоплата"))

    def test_live_review_rows(self):
        row = json.dumps(list(self.issue.values()))
        self.assertEqual(parse_review(row, "Оплата"), {"issues": [self.issue]})
        general = dict(self.issue, quote="")
        other = json.dumps(list(general.values()))
        for reply in (row + "\n" + other, "[" + row + "," + other + "]"):
            self.assertEqual(parse_review(reply, "Оплата"), {"issues": [self.issue, general]})
        malformed = row + '\n["Нет в документе", "a", "b", "c"]\n["обрыв"'
        self.assertEqual(parse_review(malformed, "Оплата"), {"issues": [self.issue], "partial": True})
        self.assertEqual(parse_review("[]", "Оплата"), {"issues": []})
        for reply in ("", "нет", '{"issues":[', '["обрыв"'):
            with self.assertRaises(ValueError):
                parse_review(reply, "Оплата")

    def test_reversed_citations_require_both_passages(self):
        reply = json.dumps(["Выводы\nОплата", "Срок", "Нет даты", "Укажите срок"])
        result = parse_review(reply, "Оплата\nУсловия\nВыводы")
        self.assertEqual(result["issues"], [dict(self.issue, quote="Выводы", related=["Оплата"])])
        with self.assertRaises(ValueError):
            parse_review(reply, "Выводы")

    def test_review_limits_before_model(self):
        for value in ("  ", [], "а" * 50001):
            with self.assertRaises(RequestError):
                contract_request({"action": "review", "text": value}, self.factory)
        self.factory.assert_not_called()
