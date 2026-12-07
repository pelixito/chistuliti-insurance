import base64
import json
import unittest
from io import BytesIO
from threading import Thread
from types import SimpleNamespace
from unittest.mock import patch
from urllib.request import Request, urlopen

from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from policy_analysis.analysis import RequestError
from policy_analysis.risk_report import build_risk_report
from policy_analysis.web import make_server
from test_retrieval import policy_with_pages


class ReportModel:
    def __init__(self, *, approved=True, quote=None, kind="policy", severity="medium"):
        self.severity = severity
        self.approved = approved
        self.quote = quote
        self.kind = kind
        self.requests = []

    def invoke(self, messages):
        data = json.loads(messages[-1].content)
        self.requests.append(data)
        if "findings" in data:
            result = {
                "supported_topics": ["limits"] if self.approved else [],
                "risk_levels": {"limits": self.severity},
            }
        else:
            passage = next(p for p in data["passages"] if p["document_kind"] == self.kind
                           and ("франшиза" in p["text"].lower() or "deductible" in p["text"]))
            russian = "rubles" not in passage["text"]
            restriction = "Безусловная франшиза 15 000 руб." if russian else "Указана франшиза."
            result = {"findings": [{
                "topic": "limits", "restriction": restriction,
                "consequence": "При покрываемом ущербе эта сумма остаётся за владельцем.",
                "citations": [{"index": passage["index"], "quote": self.quote or passage["text"]}],
            }]}
        return SimpleNamespace(content=json.dumps(result, ensure_ascii=False))


class RiskReportTests(unittest.TestCase):
    payload = {"filename": "kasko.pdf", "pdf_base64": "fixture"}

    def finding(self, report):
        return next(topic for topic in report["topics"] if topic["id"] == "limits")

    def test_confirms_restriction_and_effect_with_page_and_clause(self):
        policy = policy_with_pages("2.1. Безусловная франшиза 15 000 руб.")
        model = ReportModel()
        with patch("policy_analysis.risk_report.read_uploaded_policy", return_value=policy):
            report = build_risk_report(self.payload, lambda: model)
        topic = self.finding(report)
        self.assertEqual(report["status"], "completed")
        self.assertEqual(len(report["topics"]), 5)
        self.assertIsNone(topic["clarification"])
        self.assertIn("за владельцем", topic["finding"]["consequence"])
        self.assertEqual(topic["finding"]["severity"], "medium")
        self.assertEqual(topic["finding"]["citations"][0]["source"]["page"], 1)
        self.assertEqual(topic["finding"]["citations"][0]["source"]["clause_number"], "2.1")
        self.assertTrue(all(t["clarification"] for t in report["topics"] if t["id"] != "limits"))

    def test_invalid_risk_level_does_not_remove_a_cited_finding(self):
        policy = policy_with_pages("2.1. Безусловная франшиза 15 000 руб.")
        with patch("policy_analysis.risk_report.read_uploaded_policy", return_value=policy):
            report = build_risk_report({"filename": "kasko.pdf", "pdf_base64": "pdf"},
                                       lambda: ReportModel(severity="critical"))
        self.assertIsNone(self.finding(report)["finding"]["severity"])

    def test_invented_quote_and_unsupported_consequence_stay_unconfirmed(self):
        policy = policy_with_pages("2.1. Безусловная франшиза 15 000 руб.")
        for model in (ReportModel(quote="Не выплачивается никогда."), ReportModel(approved=False)):
            with self.subTest(model=model), patch(
                "policy_analysis.risk_report.read_uploaded_policy", return_value=policy
            ):
                report = build_risk_report(self.payload, lambda: model)
                self.assertIsNone(self.finding(report)["finding"])
                self.assertTrue(self.finding(report)["clarification"])

    def test_amount_must_be_present_in_the_citation(self):
        policy = policy_with_pages("2.1. Безусловная франшиза 10 000 руб.")
        model = ReportModel()
        with patch("policy_analysis.risk_report.read_uploaded_policy", return_value=policy):
            report = build_risk_report(self.payload, lambda: model)
        self.assertIsNone(self.finding(report)["finding"])
        self.assertEqual(len(model.requests), 1)

    def test_rejects_rules_as_the_primary_pdf(self):
        policy = policy_with_pages("ПРАВИЛА СТРАХОВАНИЯ КАСКО\n3.1. Безусловная франшиза 15 000 руб.")
        with patch("policy_analysis.risk_report.read_uploaded_policy", return_value=policy):
            with self.assertRaises(RequestError) as error:
                build_risk_report(self.payload, lambda: self.fail("Модель вызвана без полиса"))
        self.assertEqual(error.exception.status, 400)

    def test_other_policy_headings_are_rejected_before_model_call(self):
        for title in ("ПОЛИС ДМС", "Полис ОСАГО № 123", "Договор добровольного медицинского страхования"):
            with self.subTest(title=title):
                policy = policy_with_pages(f"{title}\n2.1. Франшиза.")
                with patch("policy_analysis.risk_report.read_uploaded_policy", return_value=policy):
                    with self.assertRaises(RequestError) as error:
                        build_risk_report(self.payload, lambda: self.fail("Вызвана модель для другого вида"))
                self.assertEqual(error.exception.status, 400)
                self.assertIn("КАСКО", str(error.exception))

    def test_missing_matching_rules_keep_policy_evidence(self):
        policy = policy_with_pages(
            "1.1. Договор заключён на основании Правил страхования КАСКО редакции №3.\n"
            "2.1. Безусловная франшиза 15 000 руб."
        )
        other = policy_with_pages("ПРАВИЛА КАСКО\n3.1. Франшиза 100 000 руб.")
        model = ReportModel()
        with patch("policy_analysis.risk_report.read_uploaded_policy", return_value=policy):
            # linked_rules uses the original PDF reader for the attachment.
            with patch("policy_analysis.analysis.read_uploaded_policy", return_value=other):
                report = build_risk_report({**self.payload, "rules_document": {}}, lambda: model)
        self.assertIsNotNone(report["missing_source"])
        self.assertIsNone(report["rules_origin"])
        self.assertIsNotNone(self.finding(report)["finding"])
        self.assertTrue(all(p["document_kind"] == "policy" for p in model.requests[0]["passages"]))

    def test_only_matched_unmodified_rules_reach_model(self):
        policy = policy_with_pages("2.1. Пункт 3.2 Правил не применяется.")
        rules = policy_with_pages("3.1. Безусловная франшиза 15 000 руб.\n3.2. Франшиза 100 000 руб.")
        model = ReportModel(kind="rules")
        with patch("policy_analysis.risk_report.read_uploaded_policy", return_value=policy), patch(
            "policy_analysis.risk_report.linked_rules", return_value=(rules, "registry", None)
        ):
            report = build_risk_report(self.payload, lambda: model)
        self.assertEqual(report["rules_origin"], "registry")
        self.assertEqual(self.finding(report)["finding"]["citations"][0]["source"]["document_kind"], "rules")
        self.assertNotIn("100 000", json.dumps(model.requests[0], ensure_ascii=False))

    def test_http_report_reads_pdf_and_does_not_require_incident(self):
        writer = PdfWriter()
        page = writer.add_blank_page(width=400, height=400)
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): DictionaryObject({
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            })}),
        })
        content = DecodedStreamObject()
        content.set_data(b"BT /F1 14 Tf 50 350 Td (2.1. The deductible is 15000 rubles.) Tj ET")
        page.replace_contents(content)
        stream = BytesIO()
        writer.write(stream)
        payload = {"filename": "kasko.pdf", "pdf_base64": base64.b64encode(stream.getvalue()).decode()}
        model = ReportModel()
        with make_server(0, model_factory=lambda: model) as server:
            thread = Thread(target=server.serve_forever)
            thread.start()
            try:
                request = Request(f"http://127.0.0.1:{server.server_port}/api/risk-report",
                                  json.dumps(payload).encode(),
                                  headers={"Content-Type": "application/json"})
                with urlopen(request, timeout=5) as response:
                    report = json.load(response)
            finally:
                server.shutdown()
                thread.join()
        self.assertEqual(report["document"]["filename"], "kasko.pdf")
        self.assertEqual(report["document"]["page_count"], 1)
        self.assertIn("The deductible is 15000 rubles.", self.finding(report)["finding"]["citations"][0]["quote"])


if __name__ == "__main__":
    unittest.main()
