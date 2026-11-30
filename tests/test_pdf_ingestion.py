import json
import subprocess
import sys
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path

from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from policy_analysis.pdf_ingestion import PdfInputError, read_policy_pdf


def write_pdf(path: Path, page_texts: list[str], *, encrypted: bool = False) -> None:
    writer = PdfWriter()
    for text in page_texts:
        page = writer.add_blank_page(width=200, height=200)
        if not text:
            continue

        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({
                NameObject("/F1"): DictionaryObject({
                    NameObject("/Type"): NameObject("/Font"),
                    NameObject("/Subtype"): NameObject("/Type1"),
                    NameObject("/BaseFont"): NameObject("/Helvetica"),
                }),
            }),
        })
        contents = DecodedStreamObject()
        contents.set_data(f"BT /F1 12 Tf 20 160 Td ({text}) Tj ET".encode("ascii"))
        page.replace_contents(contents)

    if encrypted:
        writer.encrypt("test-password")
    writer.write(path)


class ReadPolicyPdfTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temporary_dir.cleanup)
        self.path = Path(temporary_dir.name) / "полис.pdf"

    def test_keeps_document_id_and_page_numbers(self) -> None:
        write_pdf(self.path, ["Hail coverage", "", "Wear exclusion"])

        policy = read_policy_pdf(self.path)

        self.assertEqual(policy.document_id, sha256(self.path.read_bytes()).hexdigest())
        self.assertEqual(policy.source, self.path.name)
        self.assertEqual([page.page_number for page in policy.pages], [1, 2, 3])
        self.assertEqual(
            [page.text for page in policy.pages], ["Hail coverage", "", "Wear exclusion"]
        )

    def test_rejects_pdf_without_extractable_text(self) -> None:
        write_pdf(self.path, ["", "   "])

        with self.assertRaisesRegex(PdfInputError, "нет извлекаемого текста"):
            read_policy_pdf(self.path)

    def test_rejects_corrupt_pdf(self) -> None:
        self.path.write_bytes(b"%PDF-1.7\ntruncated")

        with self.assertRaisesRegex(PdfInputError, "некорректный PDF"):
            read_policy_pdf(self.path)

    def test_rejects_missing_file(self) -> None:
        with self.assertRaisesRegex(PdfInputError, "Не удалось открыть"):
            read_policy_pdf(self.path)

    def test_rejects_encrypted_pdf(self) -> None:
        write_pdf(self.path, ["Hail coverage"], encrypted=True)

        with self.assertRaisesRegex(PdfInputError, "защищён паролем"):
            read_policy_pdf(self.path)

    def test_cli_outputs_json(self) -> None:
        write_pdf(self.path, ["Hail coverage"])

        result = self.run_cli()

        self.assertEqual(result.returncode, 0, result.stderr)
        policy = json.loads(result.stdout)
        self.assertEqual(policy["pages"], [{"page_number": 1, "text": "Hail coverage"}])

    def test_cli_sends_input_error_to_stderr(self) -> None:
        result = self.run_cli()

        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")
        self.assertIn("Не удалось открыть", result.stderr)

    def run_cli(self) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-X", "utf8", "-m", "policy_analysis", str(self.path)],
            capture_output=True,
            encoding="utf-8",
            check=False,
        )
