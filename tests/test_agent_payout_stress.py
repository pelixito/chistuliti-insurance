"""Проверка порогов и источников КАСКО без подключения к GigaChat."""

import unittest
from unittest.mock import patch

from policy_analysis.analysis import analyze
from policy_analysis.conditions import LOSS_QUESTION
from test_agent_kasko_conditions import Offline
from test_retrieval import policy_with_pages


class PayoutStress(unittest.TestCase):
    def examine(self, amount="", *, date="31.12.2026", kind="Безусловная", turns=()):
        policy = policy_with_pages(
            "1. Полис КАСКО.",
            "2. Страховым случаем является повреждение автомобиля в результате ДТП. Лимит выплаты 80 000 руб.",
            f"3. {kind} франшиза 15 000 руб.",
            "4. Срок действия полиса с 01.01.2026 по 31.12.2026 включительно.",
        )
        payload = {"facts": f"Попал в ДТП. Дата события {date}. {amount}".strip(),
                   "event_id": "accident", "clarifications": list(turns)}
        with patch("policy_analysis.analysis.read_uploaded_policy", return_value=policy):
            answer = analyze(payload, lambda: Offline(status="confirmed"), policy_only=True)
        for ref in (answer.get("verdict") or answer).get("citations", []):
            src = ref["source"]
            self.assertEqual(src["document_kind"], "policy")
            self.assertEqual(src["document_id"], policy.document_id)
            self.assertEqual(src["clause_number"], str(src["page"]))
            self.assertIn(ref["quote"], policy.pages[src["page"] - 1].text)
        return answer

    def test_payout_keeps_limit_amount_type_and_sources(self):
        for kind in ("Безусловная", "Условная"):
            with self.subTest(kind=kind):
                result = self.examine("Ущерб составил 140 000 ₽.", kind=kind)
                self.assertEqual(result["status"], "decided", result)
                v = result["verdict"]
                self.assertEqual(v["outcome"], "payout")
                self.assertEqual(v["loss_rub"], 140_000)
                self.assertEqual(v["limit_rub"], 80_000)
                self.assertEqual(v["deductible_rub"], 15_000)
                self.assertEqual(v["deductible_kind"], kind.lower())
                self.assertTrue({2, 3}.issubset({c["source"]["page"] for c in v["citations"]}))

    def test_repair_estimate(self):
        v = self.examine("Калькуляция 140 000 ₽.")["verdict"]
        self.assertIsNotNone(v)
        self.assertEqual(v["loss_rub"], 140_000)
        result = self.examine("Калькуляция 90 000 ₽. Ущерб 15 000 ₽.")
        self.assertIsNone(result["verdict"])
        self.assertEqual(result["question"], LOSS_QUESTION)

    def test_threshold_uses_deductible_page(self):
        for loss in (14_999, 15_000):
            with self.subTest(loss=loss):
                result = self.examine(f"Ущерб {loss} руб.")
                self.assertEqual(result["status"], "decided", result)
                self.assertEqual(result["verdict"]["outcome"], "denied")
                self.assertEqual(result["verdict"]["source"]["page"], 3)

    def test_clarify_loss_before_payment(self):
        for amount in ("", "Ущерб 10 000 ₽. Стоимость ремонта 50 000 ₽."):
            question = self.examine(amount)
            self.assertIsNone(question["verdict"])
            self.assertEqual(question["question"], LOSS_QUESTION)
        v = self.examine(turns=[{"question": LOSS_QUESTION, "answer": "15 001 ₽"}])["verdict"]
        self.assertEqual(v["outcome"], "payout")
        self.assertEqual(v["loss_rub"], 15_001)

    def test_outside_period_uses_date_page(self):
        v = self.examine("Ущерб 16 000 ₽.", date="01.01.2027")["verdict"]
        self.assertEqual(v["outcome"], "denied")
        self.assertEqual(v["source"]["page"], 4)
