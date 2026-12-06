import base64
import json
import unittest
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from types import SimpleNamespace
from unittest.mock import patch
from urllib.request import Request, urlopen

from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from policy_analysis.registry import _read_pinned_rules
from policy_analysis.web import make_server


def text_pdf(*lines):
    """Создать текстовый PDF в памяти с отображением кодов кириллицы в Unicode."""
    writer = PdfWriter()
    page = writer.add_blank_page(width=700, height=800)
    charset = sorted(set("".join(lines)))
    charcodes = {char: index for index, char in enumerate(charset, start=1)}
    cmap = DecodedStreamObject()
    mappings = "\n".join(f"<{code:02X}> <{ord(char):04X}>" for char, code in charcodes.items())
    cmap.set_data((
        "/CIDInit /ProcSet findresource begin\n12 dict begin\nbegincmap\n/CMapType 2 def\n"
        "1 begincodespacerange\n<00> <FF>\nendcodespacerange\n"
        f"{len(charcodes)} beginbfchar\n{mappings}\nendbfchar\n"
        "endcmap\nCMapName currentdict /CMap defineresource pop\nend\nend"
    ).encode("ascii"))
    font = DictionaryObject({
        NameObject("/Type"): NameObject("/Font"),
        NameObject("/Subtype"): NameObject("/Type1"),
        NameObject("/BaseFont"): NameObject("/Helvetica"),
        NameObject("/ToUnicode"): cmap,
    })
    page[NameObject("/Resources")] = DictionaryObject({
        NameObject("/Font"): DictionaryObject({NameObject("/F1"): font}),
    })
    content = DecodedStreamObject()
    commands = [
        f"1 0 0 1 36 {750 - 20 * index} Tm <{bytes(charcodes[char] for char in line).hex()}> Tj"
        for index, line in enumerate(lines)
    ]
    content.set_data(("BT /F1 12 Tf\n" + "\n".join(commands) + "\nET").encode("ascii"))
    page.replace_contents(content)
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


RULES_URL = "https://registry.example/kasko-2025-05-29.pdf"
QUESTION = "В какой срок подать заявление о страховом случае?"
RULES_CLAUSE = "9.2.5. Подать заявление о страховом случае в течение 5 календарных дней."
RULES_REF = ("1. Договор заключён на условиях Правил «страхования средств",
             "наземного транспорта» от 29 мая 2025 года.")
POLICY_CLAUSE = "2.1. По данному полису подать заявление о страховом случае в течение 10 календарных дней."


POLICY_REFERRAL = "2.1. Срок подачи заявления о страховом случае указан в Правилах страхования."


class EvidenceModel:
    def invoke(self, messages):
        prompt = messages[-1].content
        if prompt == QUESTION:
            reply = {"event_id": "document_question"}
        else:
            data = json.loads(prompt)
            if "quotes" in data:
                reply = {"supported": True}
            else:
                reply = {"status": "insufficient_evidence"}
                for text, answer in ((POLICY_CLAUSE, "10 календарных дней."),
                                     (RULES_CLAUSE, "5 календарных дней."),
                                     (POLICY_REFERRAL, "Срок указан в Правилах страхования.")):
                    passage = next((p for p in data["passages"] if text in p["text"]), None)
                    if passage is not None:
                        reply = {"status": "answered", "answer": answer,
                                 "citations": [{"index": passage["index"], "quote": text}]}
                        break
        return SimpleNamespace(content=json.dumps(reply, ensure_ascii=False))


class RegistryPipelineTests(unittest.TestCase):
    def setUp(self):
        self.rules = text_pdf("ПРАВИЛА СТРАХОВАНИЯ", RULES_CLAUSE)
        self.entry = {
            "source": RULES_URL, "insurer": "АльфаСтрахование", "insurance_type": "kasko",
            "kind": "rules", "edition": "2025-05-29", "title": "страхования средств наземного транспорта",
            "sha256": sha256(self.rules).hexdigest(),
        }
        directory = self.enterContext(TemporaryDirectory())
        self.catalog = Path(directory) / "registry.json"
        self.addCleanup(_read_pinned_rules.cache_clear)
        self.enterContext(patch("policy_analysis.registry.PUBLIC_RULES_REGISTRY", self.catalog))
        self.download = self.enterContext(patch(
            "policy_analysis.pdf_ingestion.urlopen", side_effect=lambda *args, **kwargs: BytesIO(self.rules),
        ))

    def ask(self, entries, *lines, reference=RULES_REF, insurer=("Страховщик", "АО «АльфаСтрахование»")):
        self.catalog.write_text(json.dumps(entries, ensure_ascii=False), encoding="utf-8")
        policy = text_pdf("Полис КАСКО", *insurer, *reference, *lines)
        with make_server(0, model_factory=EvidenceModel) as server:
            thread = Thread(target=server.serve_forever)
            thread.start()
            try:
                payload = {"filename": "policy.pdf", "pdf_base64": base64.b64encode(policy).decode(), "facts": QUESTION}
                request = Request(f"http://127.0.0.1:{server.server_port}/api/analyze", json.dumps(payload).encode(),
                                  headers={"Content-Type": "application/json"})
                with urlopen(request, timeout=5) as response:
                    return json.load(response)
            finally:
                server.shutdown()
                thread.join()

    def test_one_policy_downloads_registered_edition_and_cites_rules(self):
        result = self.ask({"wrong": {**self.entry, "edition": "2025-05-30", "source": "https://registry.example/other.pdf"},
                           "right": self.entry}, "Сайт страховщика: https://untrusted.example/rules.pdf.")
        self.download.assert_called_once_with(RULES_URL, timeout=15)
        self.assertEqual((result["status"], result["rules_origin"], result["message"]),
                         ("answered", "registry", "5 календарных дней."))
        citation, = result["citations"]
        self.assertEqual(citation["quote"], RULES_CLAUSE)
        self.assertEqual(citation["source"], {
            "document_id": self.entry["sha256"], "document_kind": "rules", "source_file": "kasko-2025-05-29.pdf",
            "pdf_url": RULES_URL, "page": 1, "clause_number": "9.2.5",
        })

    def test_known_insurer_alias_and_quoted_rules_name_match(self):
        result = self.ask(
            {"right": {**self.entry, "insurer_aliases": ["Альфа Страхование"]}},
            reference=("1. Договор заключён на условиях «Правил страхования средств наземного транспорта»",
                       "от 29.05.2025."),
            insurer=("2. Страховщик — АО «Альфа Страхование».",),
        )
        self.download.assert_called_once_with(RULES_URL, timeout=15)
        self.assertEqual((result["status"], result["rules_origin"]), ("answered", "registry"))

    def test_policy_referral_is_not_the_final_answer_when_rule_is_available(self):
        result = self.ask({"right": self.entry}, POLICY_REFERRAL)
        self.download.assert_called_once_with(RULES_URL, timeout=15)
        self.assertEqual((result["status"], result["rules_origin"], result["message"]),
                         ("answered", "registry", "5 календарных дней."))
        self.assertEqual(result["citations"][0]["source"]["document_kind"], "rules")

    def test_policy_answer_has_priority_and_does_not_download_rules(self):
        result = self.ask({"right": self.entry}, POLICY_CLAUSE)
        self.download.assert_not_called()
        self.assertEqual((result["status"], result["message"]), ("answered", "10 календарных дней."))
        citation, = result["citations"]
        self.assertEqual(citation["quote"], POLICY_CLAUSE)
        self.assertEqual(citation["source"]["document_kind"], "policy")

    def test_unknown_edition_or_ambiguous_match_never_downloads(self):
        for entries in ({"wrong": {**self.entry, "edition": "2025-05-30"}},
                        {"opaque": {**self.entry, "edition": "1 редакция 2025"}},
                        {"first": self.entry, "second": {**self.entry, "source": "https://registry.example/other.pdf"}}):
            with self.subTest(entries=entries):
                result = self.ask(entries)
                self.download.assert_not_called()
                self.assertEqual(result["status"], "insufficient_evidence")
                self.assertTrue(result["requires_rules"])
                self.assertIsNone(result["verdict"])
                self.assertIn("2025-05-29", result["message"])

    def test_policy_without_fixed_edition_does_not_assume_latest_rules(self):
        result = self.ask({"right": self.entry}, reference=(
            "1. Договор заключён на условиях Правил страхования средств наземного транспорта",
            "в редакции, действующей на дату заключения полиса.",
        ))
        self.download.assert_not_called()
        self.assertEqual(result["status"], "insufficient_evidence")
        self.assertNotIn("2025-05-29", result["message"])

    def test_wrong_hash_does_not_produce_an_answer(self):
        result = self.ask({"bad": {**self.entry, "sha256": "0" * 64}})
        self.download.assert_called_once_with(RULES_URL, timeout=15)
        self.assertEqual(result["status"], "insufficient_evidence")
        self.assertTrue(result["requires_rules"])
        self.assertNotIn("citations", result)

    def test_local_rules_file_works_without_network(self):
        (self.catalog.parent / "rules.pdf").write_bytes(self.rules)
        result = self.ask({"right": {**self.entry, "source": "rules.pdf"}})
        self.download.assert_not_called()
        self.assertEqual((result["status"], result["rules_origin"]), ("answered", "registry"))
        self.assertEqual(result["citations"][0]["source"]["source_file"], "rules.pdf")


if __name__ == "__main__":
    unittest.main()
