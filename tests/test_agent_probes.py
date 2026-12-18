import unittest
from io import BytesIO
from unittest.mock import patch
from zipfile import ZipFile

from checks.policy_probe import probe
from policy_analysis.pdf_ingestion import PdfInputError
from test_retrieval import policy_with_pages


class ProbeTests(unittest.TestCase):
    def archive(self):
        buf = BytesIO()
        with ZipFile(buf, "w") as archive:
            archive.writestr("kasko-51.csv", "Происхождение,PDF в архиве\nОпубликованный документ,pdf/kasko-5.pdf\n"
                             "Синтетический договор,pdf/SYN-001.pdf\n")
            archive.writestr("pdf/kasko-5.pdf", b"pdf")
        return buf

    def test_only_public_rows_and_no_raw_text(self):
        with patch("checks.policy_probe.read_policy_pdf_bytes",
                   return_value=policy_with_pages("1. Угон покрывается.", "2. Град не покрывается.")) as reader:
            rows = list(probe(self.archive()))
        self.assertEqual(len(rows), 5)
        reader.assert_called_once()
        self.assertNotIn("покрывается", str(rows))
        statuses = {row["event"]: row["status"] for row in rows}
        self.assertEqual(statuses["theft"], "coverage")
        self.assertEqual(statuses["hail"], "only_exclusions")
        self.assertEqual(statuses["parking"], "none")

    def test_parser_error_is_counted(self):
        with patch("checks.policy_probe.read_policy_pdf_bytes", side_effect=PdfInputError("bad")):
            self.assertEqual([row["status"] for row in probe(self.archive())], ["pdf_error"] * 5)

    def test_reference_requires_another_pass(self):
        with patch("checks.policy_probe.read_policy_pdf_bytes",
                   return_value=policy_with_pages("1. Применяются правила редакции 1.")):
            self.assertEqual([row["status"] for row in probe(self.archive())], ["rules_required"] * 5)
