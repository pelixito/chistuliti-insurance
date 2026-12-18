"""Проверка экспорта редактора на системных шрифтах Windows."""
import base64
from io import BytesIO
import os
import unittest

from pypdf import PdfReader

from policy_analysis.contracts import FONTS, contract_request


@unittest.skipUnless(os.name == "nt", "Проверка реальных шрифтов Windows")
class WindowsContractTests(unittest.TestCase):
    def test_pdf_all_windows_styles(self):
        runs = [{"font": font, "bold": bold, "italic": italic, "text": "Договор № 10 на 150 ₽"}
                for font in FONTS for bold in (False, True) for italic in (False, True)]
        payload = {"action": "pdf", "blocks": [{"runs": [run]} for run in runs]}
        result = contract_request(payload, None)
        pdf = PdfReader(BytesIO(base64.b64decode(result["data"])))
        text = "\n".join(page.extract_text() for page in pdf.pages)
        self.assertEqual(text.count("Договор № 10 на 150 ₽"), len(runs))
