import base64
import json
import os
import unittest
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

from pypdf import PdfReader, PdfWriter

from policy_analysis.analysis import analyze


_CORPUS = os.environ.get("INSURANCE_FULL_PDF_DIR")


def _contract_pdf(source):
    if len(PdfReader(BytesIO(source)).pages) != 43:
        raise ValueError("Ожидался оригинал закупочной документации на 43 страницах")
    writer = PdfWriter()
    writer.append(BytesIO(source), pages=(22, 43))
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


class EvidenceModel:
    def __init__(self, case, answer, search_query=None):
        self.case = case
        self.answer = answer
        self.calls = 0
        self.search_query = search_query

    def invoke(self, messages):
        self.calls += 1
        clause, page, quote = self.case
        if self.calls == 1:
            data = {"event_id": "document_question", "search_query": self.search_query}
        else:
            request = json.loads(messages[-1].content)
            if self.calls == 2:
                passage = next((p for p in request["passages"] if (p["clause_number"], p["page"]) == (clause, page)
                                and quote in " ".join(p["text"].split())), None)
                if passage is None:
                    raise AssertionError(f"В контекст модели не попал пункт {clause} на странице {page}")
                data = {"status": "answered", "answer": self.answer,
                        "citations": [{"index": passage["index"], "quote": quote}]}
            else:
                data = {"supported": [" ".join(text.split()) for text in request["quotes"]] == [quote]}
        return SimpleNamespace(content=json.dumps(data, ensure_ascii=False))


@unittest.skipUnless(_CORPUS, "Укажите INSURANCE_FULL_PDF_DIR по инструкции в tests/README.md")
class FullPdfTests(unittest.TestCase):
    def check_answer(self, filename, fingerprint, pages, question, case, answer, wrong_answer, *, section=False, search_query=None):
        source = (Path(_CORPUS) / filename).read_bytes()
        self.assertEqual(sha256(source).hexdigest(), fingerprint)
        content = _contract_pdf(source) if section else source
        self.assertEqual(len(PdfReader(BytesIO(content)).pages), pages)
        payload = {"filename": filename, "pdf_base64": base64.b64encode(content).decode(), "facts": question}
        model = EvidenceModel(case, answer, search_query)
        result = analyze(payload, lambda: model)
        self.assertEqual(result["status"], "answered", result)
        citation, = result["citations"]
        self.assertEqual((citation["source"]["clause_number"], citation["source"]["page"]), case[:2])
        self.assertEqual(" ".join(citation["quote"].split()), case[2])
        self.assertEqual(model.calls, 3)

        model = EvidenceModel(case, wrong_answer, search_query)
        result = analyze(payload, lambda: model)
        self.assertEqual(result["status"], "insufficient_evidence", result)
        self.assertEqual(model.calls, 2)

    def test_notice_period_in_dms_contract(self):
        self.check_answer(
            "dms-procurement.pdf", "de2073d869ccb4246981dbc7c515f4b927386ba2bcca1d47cd1f15ab48bba65f", 21,
            "За сколько дней страховщик должен письменно уведомить страхователя о досрочном расторжении договора?",
            ("7.8", 13, "Страховщик обязан уведомить Страхователя письменно не менее чем за 30 (тридцать) календарных дней до даты предполагаемого расторжения."),
            "Не менее чем за 30 календарных дней до предполагаемого расторжения.",
            "Не менее чем за 10 календарных дней до предполагаемого расторжения.", section=True,
        )

    def test_application_period_in_kasko_rules(self):
        self.check_answer(
            "kasko-rules.pdf", "9a99eb09e431293542bea4ec47ce9339d686e0ede41dc539fe676c5b6d78bc99", 35,
            "В течение скольких календарных дней подать письменное заявление о страховом событии по имущественному страхованию?",
            ("9.2.5", 15, "В течение 5 календарных дней с момента наступления события по имущественному страхованию"),
            "В течение 5 календарных дней с момента события по имущественному страхованию.",
            "В течение 5 рабочих дней с момента события по имущественному страхованию.",
        )

    def test_application_period_is_retrieved_when_the_question_also_describes_damage(self):
        self.check_answer(
            "kasko-rules.pdf", "9a99eb09e431293542bea4ec47ce9339d686e0ede41dc539fe676c5b6d78bc99", 35,
            "Куда и когда писать в страховую, если на машину дерево упало? Мне нужен именно срок подачи письменного заявления.",
            ("9.2.5", 15, "В течение 5 календарных дней с момента наступления события по имущественному страхованию"),
            "В течение 5 календарных дней с момента события по имущественному страхованию.",
            "В течение 5 рабочих дней с момента события по имущественному страхованию.",
            search_query="срок подачи письменного заявления в страховую при падении дерева на машину",
        )

    def test_review_period_in_dms_rules(self):
        self.check_answer(
            "dms-rules.pdf", "7d49160dcc354462a2e8199f40d6298522cd2f03d5ab2b02a36da4eacaa9a4fc", 21,
            "Сколько рабочих дней страховщик рассматривает документы после получения последнего документа?",
            ("10.5.2", 20, "в течение 30 рабочих дней с даты получения последнего из документов (если иной срок не предусмотрен договором страхования)"),
            "30 рабочих дней с даты получения последнего документа, если договором не предусмотрен иной срок.",
            "35 рабочих дней с даты получения последнего документа.",
        )
