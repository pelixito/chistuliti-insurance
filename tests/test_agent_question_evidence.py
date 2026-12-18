import json
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

from policy_analysis.document_questions import answer_document_question
from test_retrieval import policy_with_pages


class QuestionEvidenceTests(unittest.TestCase):
    def test_explanation_does_not_promise_payment_even_with_valid_source(self):
        policy = policy_with_pages("1. Полис ДМС. Приём терапевта по согласованию.")
        for answer in ("Запись к терапевту будет оплачена.", "Страховщик выплатит возмещение.",
                       "Вам откажут в оплате.", "Приём точно оплатят.", "Выплата гарантирована."):
            with self.subTest(answer=answer):
                result = self.ask(policy, "Оплатят приём?", {"status": "answered", "answer": answer,
                                  "source_ids": ["P0"]}, mode="case")
                self.assertEqual(result["status"], "insufficient_evidence")
        self.assertNotIn('"citations"', self.instructions[0])

    def ask(self, policy, question, draft, *, approved=True, **options):
        self.requests = []
        self.instructions = []

        def invoke(messages):
            payload = json.loads(messages[-1].content)
            self.requests.append(payload)
            self.instructions.append(messages[0].content)
            if "passages" in payload:
                body = draft(payload["passages"]) if callable(draft) else draft
            else:
                body = {"approved": approved}
            return SimpleNamespace(content=json.dumps(body, ensure_ascii=False))

        with patch("policy_analysis.document_questions.ranked_rule_fragments", return_value={}):
            return answer_document_question(policy, question, SimpleNamespace(invoke=invoke), **options)

    def test_dms_procedure_and_payment_form_survive_generic_matches(self):
        for question, clause in (
            ("Врач назначил МРТ в этой клинике.", "Магнитно-резонансная томография исключена."),
            ("Я оплатила приём сама. Вернут деньги?", "Страховая выплата производится в натуральной форме."),
            ("Можно пройти УЗИ?", "Ультразвуковое исследование проводят по направлению."),
        ):
            with self.subTest(question=question):
                filler = [f"{i}. {question} Контактные данные." for i in range(1, 25)]
                policy = policy_with_pages("Полис ДМС", *filler, "28. " + clause)
                self.ask(policy, question, {"status": "insufficient_evidence"})
                passages = self.requests[0]["passages"]
                self.assertIn("28", {p["clause_number"] for p in passages})
                self.assertLessEqual(len(passages), 20)
                self.assertLessEqual(sum(len(p["text"]) for p in passages), 12000)

    def test_reference_preserves_risk_exclusion_heading_and_child(self):
        question = "Мне показали полис на другой автомобиль. Можно взыскать ущерб?"
        filler = [f"{i}. {question}" for i in range(1, 25)]
        policy = policy_with_pages("Правила ОСАГО", *filler,
                                   "30. Страховым случаем является наступление ответственности владельца.",
                                   "31. К страховому риску не относятся следующие случаи.",
                                   "31.1. Причинение вреда при использовании иного транспортного средства.")
        self.ask(policy, question, {"status": "insufficient_evidence"}, reference_only=True)
        self.assertTrue({"30", "31", "31.1"} <= {p["clause_number"] for p in self.requests[0]["passages"]})

    def test_two_ids_bind_to_whole_original_passages_including_conditions(self):
        policy = policy_with_pages("1. Полис ДМС. Выбрана программа А.")
        rules = policy_with_pages("4. В программу А входит обследование,\nесли есть направление.")

        def draft(passages):
            return {"status": "answered", "answer": "Обследование входит при наличии направления.",
                    "source_ids": [p["source_id"] for p in passages]}

        for approved in (True, False):
            with self.subTest(approved=approved):
                result = self.ask(policy, "Входит ли обследование?", draft, rules=rules, approved=approved)
                self.assertEqual(self.requests[1]["evidence"], [
                    {"kind": "policy", "text": policy.pages[0].text},
                    {"kind": "rules", "text": rules.pages[0].text},
                ])
                if approved:
                    self.assertEqual(result["status"], "answered")
                    self.assertEqual(result["citations"][1]["quote"], rules.pages[0].text)
                    self.assertEqual(result["citations"][1]["source"]["document_kind"], "rules")
                else:
                    self.assertEqual(result["status"], "insufficient_evidence")

    def test_unknown_ambiguous_or_unverified_sources_cannot_be_approved(self):
        policy = policy_with_pages("1. Полис ДМС.")
        base = {"status": "answered", "answer": "ДМС.", "source_ids": ["P0"]}
        for overrides in ({"source_ids": ["R0"]}, {"source_ids": ["P0", "P0"]}, {"source_ids": ["P99"]},
                          {"source_ids": [True]}, {"citations": [{"index": 0, "quote": "Полис ДМС."}]}):
            with self.subTest(overrides=overrides):
                self.assertEqual(self.ask(policy, "Что за договор?", {**base, **overrides})["status"],
                                 "insufficient_evidence")
                self.assertEqual(len(self.requests), 1)
        part = policy.clause_fragments[0]
        for bad in (replace(part, text="Чужой текст."), replace(part, source=replace(part.source, document_id="b"*64))):
            result = self.ask(replace(policy, clause_fragments=(bad,)), "Что за полис?", base)
            self.assertEqual(result["status"], "insufficient_evidence")
            self.assertEqual(len(self.requests), 1)

    def test_first_person_facts_only_select_topic_in_reference_mode(self):
        policy = policy_with_pages("1. ОСАГО. Условия возмещения вреда потерпевшему.")
        question = "Меня сбили. У водителя есть ОСАГО. Получу деньги?"
        draft = {"status": "answered", "answer": "Правила описывают возмещение вреда потерпевшему.",
                 "source_ids": ["P0"], "question": "Где произошло ДТП?"}
        result = self.ask(policy, question, draft, mode="case", reference_only=True)
        self.assertEqual(result["status"], "answered")
        self.assertIsNone(result["verdict"])
        self.assertNotIn("question", result)
        self.assertIn("справка", result["message"])
        self.assertIn("только тему", self.instructions[0])
        self.assertIn("только тему", self.requests[1]["question"])

    def test_reference_rejects_personal_outcomes_even_with_valid_quote(self):
        policy = policy_with_pages("1. ОСАГО. Вред потерпевшему возмещается.")
        for text in ("Вам положено возмещение.", "Вы вправе получить выплату.",
                     "В описанной ситуации страховщик оплатит ремонт.", "Ваш ущерб возместят.",
                     "Случай признан страховым.", "Выплата гарантирована."):
            with self.subTest(text=text):
                draft = {"status": "answered", "answer": text,
                         "citations": [{"index": 0, "quote": policy.pages[0].text}]}
                answer = self.ask(policy, "Мне возместят ущерб?", draft, reference_only=True)
                self.assertEqual(answer["status"], "insufficient_evidence")
                self.assertIsNone(answer["verdict"])
                self.assertEqual(len(self.requests), 1)
