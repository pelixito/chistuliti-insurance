from io import BytesIO
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject, NumberObject

from policy_analysis import pdf_ingestion as pdf


def scanned_pdf():
    writer = PdfWriter()
    writer.add_blank_page(300, 300)
    page = writer.add_blank_page(300, 300)
    image = DecodedStreamObject()
    image.update({
        NameObject("/Subtype"): NameObject("/Image"),
        NameObject("/Height"): NumberObject(1),
        NameObject("/Width"): NumberObject(1),
        NameObject("/BitsPerComponent"): NumberObject(8),
        NameObject("/ColorSpace"): NameObject("/DeviceGray"),
    })
    image.set_data(b"\xff")
    page["/Resources"][NameObject("/XObject")] = DictionaryObject({
        NameObject("/Scan"): writer._add_object(image),
    })
    content = DecodedStreamObject()
    content.set_data(b"q 300 0 0 300 0 0 cm /Scan Do Q")
    page[NameObject("/Contents")] = writer._add_object(content)
    stream = BytesIO()
    writer.write(stream)
    return stream.getvalue()


class ScanTests(TestCase):
    def test_scan_without_ocr_tools(self):
        with patch.object(pdf.shutil, "which", return_value=None):
            with self.assertRaisesRegex(pdf.PdfInputError, "Для сканов"):
                pdf.read_policy_pdf_bytes(scanned_pdf(), "scan.pdf")

    def test_ocr_only_for_image_page_and_original_number(self):
        outputs = [SimpleNamespace(stdout=b"image"), SimpleNamespace(stdout="1. Покрыт град".encode(), stderr=b"")]
        with patch.object(pdf.subprocess, "run", side_effect=outputs) as run:
            policy = pdf._read_policy(BytesIO(scanned_pdf()), "scan.pdf", ocr_tools=("pdftoppm", "tesseract"))
        self.assertEqual(run.call_count, 2)
        self.assertIn("2", run.call_args_list[0].args[0])
        self.assertEqual(run.call_args_list[1].kwargs["input"], b"image")
        self.assertEqual(policy.pages[0].text, "")
        self.assertEqual(policy.pages[1].text, "1. Покрыт град")
        self.assertEqual(policy.clause_fragments[0].source.page_number, 2)

    def test_cache_reuses_pages_only_and_expires(self):
        pages = (pdf.PolicyPage(1, "КАСКО"),)
        with patch.object(pdf, "_page_cache", {}), patch.object(pdf, "_extract_pages", return_value=pages) as parse:
            with patch.object(pdf, "monotonic", return_value=0):
                pdf.read_policy_pdf_bytes(b"one", "one.pdf")
                renamed = pdf.read_policy_pdf_bytes(b"one", "renamed.pdf")
                self.assertEqual(renamed.source, "renamed.pdf")
                self.assertEqual(parse.call_count, 1)
            with patch.object(pdf, "monotonic", return_value=121):
                pdf.read_policy_pdf_bytes(b"one", "one.pdf")
                self.assertEqual(parse.call_count, 2)
                for i in range(5):
                    pdf.read_policy_pdf_bytes(bytes([i]), "sample.pdf")
                self.assertEqual(len(pdf._page_cache), 4)
