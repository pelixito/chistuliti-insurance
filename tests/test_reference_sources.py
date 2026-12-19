import csv
import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from policy_analysis import reference_sources as sources


class ReferenceSourcesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.row = ["DMS-001", "Форма договора", "Название", "https://example.org/a.pdf",
                    "3–4", "PDF/DMS-001.pdf"]
        self.data = b"%PDF-1.7"
        self.text = ["Страхование " * 120, "Страница вторая"]
        self.allowed = {}

    def archive(self, *rows):
        buf = io.StringIO()
        csv.writer(buf).writerows([["ID"], *rows])
        with ZipFile(self.root / "dms-public.zip", "w") as archive:
            archive.writestr("dms-public.csv", buf.getvalue().encode("utf-8-sig"))
            for row in rows:
                archive.writestr(row[-1], self.data)

    def allow(self, row):
        self.allowed[row[0].lower()] = hashlib.sha256(
            json.dumps(row).encode() + self.data
        ).hexdigest()

    def read(self, *texts):
        with patch.object(sources, "_APPROVED", self.allowed), patch.object(
            sources, "_read_pages", side_effect=texts
        ):
            return list(sources.iter_sources(self.root))

    def test_only_approved_files_and_metadata(self):
        self.archive(self.row)
        self.assertEqual(self.read(), [])
        self.allow(self.row)
        item, = self.read(self.text)
        self.assertEqual((item.key, item.product, item.url, item.kind, item.pages,
                          item.data, item.text_pages),
                         ("dms-001", "dms", self.row[3], self.row[1], "3–4",
                          self.data, self.text))
        self.archive([*self.row[:3], "https://example.org/b.pdf", *self.row[4:]])
        self.assertEqual(self.read(), [])
        self.data += b"changed"
        self.archive(self.row)
        self.assertEqual(self.read(), [])

    def test_scans_and_duplicate_text(self):
        other = ["DMS-002", *self.row[1:-1], "PDF/DMS-002.pdf"]
        for row in (self.row, other):
            self.allow(row)
        self.archive(self.row, other)
        self.assertEqual(self.read([self.text[0], ""], ["", ""]), [])
        self.assertEqual(len(self.read(self.text, [x.upper() + "  " for x in self.text])), 1)

    def test_missing_pdf_and_wrong_page_range(self):
        self.allow(self.row)
        with ZipFile(self.root / "dms-public.zip", "w") as archive:
            archive.writestr("dms-public.csv", "ID\n" + ",".join(self.row))
        self.assertEqual(self.read(), [])
        self.archive(self.row)
        self.assertEqual(self.read([self.text[0]]), [])
