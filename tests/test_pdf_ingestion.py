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
        lines = (
            line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            for line in text.split("\n")
        )
        draw_lines = " T* ".join(f"({line}) Tj" for line in lines)
        contents.set_data(f"BT /F1 12 Tf 14 TL 20 160 Td {draw_lines} ET".encode("ascii"))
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
        self.assertEqual(
            [(item.source.page_number, item.source.clause_number) for item in policy.clause_fragments],
            [(1, None), (3, None)],
        )

    def test_cli_links_numbered_fragments_to_their_pdf_pages(self) -> None:
        write_pdf(self.path, [
            "Policy preamble\n1. Coverage\n1.1. Wind damage\n1.2. Hail damage",
            "",
            "up to 100,000 RUB.\n2.1. Wear exclusion",
        ])

        result = self.run_cli()

        self.assertEqual(result.returncode, 0, result.stderr)
        policy = json.loads(result.stdout)
        documents = set()
        sources = []
        for fragment in policy["clause_fragments"]:
            source = fragment["source"]
            documents.add(source["document_id"])
            page = policy["pages"][source["page_number"] - 1]
            self.assertIn(fragment["text"], page["text"])
            sources.append((fragment["text"], source["page_number"], source["clause_number"]))
        self.assertEqual(documents, {policy["document_id"]})
        self.assertEqual(sources, [
            ("Policy preamble", 1, None),
            ("1. Coverage", 1, "1"),
            ("1.1. Wind damage", 1, "1.1"),
            ("1.2. Hail damage", 1, "1.2"),
            ("up to 100,000 RUB.", 3, "1.2"),
            ("2.1. Wear exclusion", 3, "2.1"),
        ])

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
