import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from policy_analysis.analysis import analyze
from test_retrieval import policy_with_pages


class DocumentModel:
    def __init__(self, answer, event_id="document_question"):
        self.answer = answer
        self.event_id = event_id
        self.calls = []

    def invoke(self, messages):
        self.calls.append(messages)
        if len(self.calls) == 1:
            data = {"event_id": self.event_id}
        else:
            data = self.answer(json.loads(messages[-1].content))
        return SimpleNamespace(content=json.dumps(data, ensure_ascii=False))


class DocumentQuestionsTests(unittest.TestCase):
    def setUp(self):
        self.policy = policy_with_pages(
            "2.2. Страховщик выплачивает возмещение в течение 10 рабочих дней после получения "
            "и составления всех необходимых документов.",
            "2.14. Страховщик освобождается от выплаты, если страхователь умышленно не принял мер для уменьшения ущерба.\n"
            "2.16. Страховщик освобождается от выплаты, если выгодоприобретатель реализовал право требования к страхователю.",
            "4.6. В случаях, не предусмотренных договором, применяется закон и правила страхования.\n"
            "5.4. Страховщик вправе изменить условия в соответствии с Правилами страхования.",
        )

    def send(self, question, model):
        with patch("policy_analysis.analysis.read_uploaded_policy", return_value=self.policy):
            return analyze({"facts": question}, lambda: model)

    def test_deadline_is_answered_from_pdf_without_rule_edition(self):
        def answer(data):
            passage = next(p for p in data["passages"] if p["clause_number"] == "2.2")
            return {"status": "answered", "answer": "В течение 10 рабочих дней после подготовки всех документов.",
                    "citations": [{"index": passage["index"], "quote": "в течение 10 рабочих дней"}]}

        model = DocumentModel(answer)
        result = self.send("в течении скольки рабочих дней страховщик должен выплатить", model)
        self.assertEqual(result["status"], "answered")
        self.assertIn("10 рабочих дней", result["message"])
        self.assertIsNone(result["verdict"])
        self.assertEqual(result["citations"][0]["source"]["page"], 1)
        self.assertEqual(result["citations"][0]["source"]["clause_number"], "2.2")
        self.assertEqual(len(model.calls), 2)

    def test_release_from_payment_may_cite_multiple_clauses(self):
        def answer(data):
            passages = [p for p in data["passages"] if p["clause_number"] in ("2.14", "2.16")]
            return {"status": "answered", "answer": "Есть два основания.",
                    "citations": [{"index": p["index"], "quote": p["text"]} for p in passages]}

        result = self.send("когда страховщик освобождается от выплаты", DocumentModel(answer))
        self.assertEqual(result["status"], "answered")
        self.assertEqual({source["source"]["clause_number"] for source in result["citations"]}, {"2.14", "2.16"})
        self.assertTrue(all(source["source"]["page"] == 2 for source in result["citations"]))

    def test_fabricated_quote_is_rejected(self):
        model = DocumentModel(lambda data: {"status": "answered", "answer": "90 дней", "citations": [
            {"index": data["passages"][0]["index"], "quote": "в течение 90 рабочих дней"},
        ]})
        result = self.send("Какой срок выплаты?", model)
        self.assertEqual(result["status"], "insufficient_evidence")
        self.assertNotIn("90", result["message"])

    def test_claim_still_checks_linked_rules(self):
        model = DocumentModel(None, "theft")
        result = self.send("Автомобиль угнали, выплатят ли мне?", model)
        self.assertEqual(result["status"], "insufficient_evidence")
        self.assertIn("редакцию", result["message"])
        self.assertEqual(len(model.calls), 1)

    def test_missing_answer_does_not_invent_external_rules(self):
        model = DocumentModel(lambda data: {"status": "insufficient_evidence", "answer": None, "citations": []})
        result = self.send("Какой перечень рисков в неназванных Правилах страхования?", model)
        self.assertEqual(result["status"], "insufficient_evidence")
        self.assertIn("в загруженном договоре", result["message"].lower())
