import json
import unittest
from types import SimpleNamespace

from policy_analysis.document_questions import answer_document_question
from test_retrieval import policy_with_pages


TITLE = "Общие правила ОСАГО"
RISK = "7.1. К страховому риску по договору относится наступление ответственности владельца."
CASE = "7.2. Страховым случаем по договору обяза-\nтельного страхования является причинение вреда потерпевшему."
EXCLUDED = "7.3. Не\u00a0относятся к страховому риску по обяза-\nтельному страхованию случаи причинения вреда:"
OTHER = "7.3.1. При эксплуатации иного транспортного средства, чем то, которое указано в договоре."
OWN = "7.3.2. Причинение водителем вреда управляе-\nмому им транспортному средству."
ASK = "Я въехал в ограждение. Моё ОСАГО оплатит мой бампер?"
GENERAL = "Правила исключают ущерб автомобилю, которым управлял причинивший вред водитель."


class OsagoReferenceTests(unittest.TestCase):
    def ask(self, policy, *, question=ASK, text=GENERAL, clauses=("7.3.2",), approval=True, reference=True):
        self.calls = []

        def invoke(messages):
            payload = json.loads(messages[-1].content)
            self.calls.append((messages[0].content, payload))
            if "passages" in payload:
                ids = [p["source_id"] for p in payload["passages"] if p["clause_number"] in clauses]
                result = {"status": "answered", "answer": text, "source_ids": ids}
            else:
                result = {"approved": approval}
            return SimpleNamespace(content=json.dumps(result, ensure_ascii=False))

        return answer_document_question(policy, question, SimpleNamespace(invoke=invoke), reference_only=reference)

    def test_exclusion_and_definition_survive_layout_breaks_and_more_than_twenty_hits(self):
        filler = [f"{i}. {ASK}" for i in range(20, 52)]
        rules = policy_with_pages(TITLE, *filler, RISK, CASE, EXCLUDED, OTHER, OWN)
        answer = self.ask(rules)
        first = self.calls[0][1]
        selected = {p["clause_number"] for p in first["passages"]}
        self.assertTrue({"7.1", "7.2", "7.3", "7.3.2"} <= selected)
        self.assertLessEqual(len(first["passages"]), 20)
        self.assertLessEqual(sum(len(p["text"]) for p in first["passages"]), 12000)
        self.assertEqual(answer["status"], "answered")
        self.assertIsNone(answer["verdict"])
        self.assertEqual([c["quote"] for c in answer["citations"]], [EXCLUDED, OWN])
        self.assertEqual([c["source"]["page"] for c in answer["citations"]], [36, 38])
        self.assertEqual([e["text"] for e in self.calls[1][1]["evidence"]], [EXCLUDED, OWN])

    def test_reference_prompt_and_review_are_about_general_conditions_only(self):
        rules = policy_with_pages(TITLE, CASE, EXCLUDED, OWN)
        answer = self.ask(rules)
        self.assertEqual(answer["status"], "answered")
        self.assertEqual(len(self.calls), 2)
        prompt, first = self.calls[0]
        self.assertNotIn("услуга описана в программе", prompt)
        self.assertNotIn("непредставленного документа", prompt)
        self.assertIn("ОСАГО", first["question"])
        self.assertIn("водител", first["question"])
        self.assertNotIn(ASK, first["question"])
        self.assertIn(first["question"], self.calls[1][1]["question"])
        self.assertNotIn(ASK, self.calls[1][1]["question"])

    def test_claim_with_unknown_cause_and_injury_have_distinct_reference_questions(self):
        rules = policy_with_pages(TITLE, CASE)
        for question, word in (("Меня сбили на переходе. Что с возмещением за травму?", "здоров"),
                               ("У меня повреждение на парковке. Причина неизвестна.", "неизвест"),
                               ("Мне показали полис на другой автомобиль. Можно взыскать ущерб?", "друг")):
            with self.subTest(question=question):
                self.ask(rules, question=question, clauses=("7.2",), approval=False)
                self.assertIn(word, self.calls[0][1]["question"].lower())
                self.assertNotIn(question, self.calls[0][1]["question"])

    def test_unknown_damage_seeks_definition_without_inferring_a_cause(self):
        question = "На стоянке обнаружил вмятину. Причина неизвестна. ОСАГО поможет?"
        self.ask(policy_with_pages(TITLE, CASE), question=question, clauses=("7.2",))
        topic = self.calls[0][1]["question"].lower()
        self.assertIn("ответственност", topic)
        self.assertIn("страхов", topic)
        self.assertNotIn("виновник", topic)

    def test_specific_procedural_question_keeps_its_topic(self):
        question = "Сколько дней отводится на осмотр повреждённого автомобиля?"
        self.ask(policy_with_pages(TITLE, CASE), question=question, clauses=("7.2",), approval=False)
        self.assertIn(question, self.calls[0][1]["question"])

    def test_owner_is_not_necessarily_the_driver_and_two_vehicles_do_not_imply_a_wrong_policy(self):
        rules = policy_with_pages(TITLE, CASE)
        for question in ("Другой водитель помял мою машину. Что с возмещением?",
                         "Я помял другой автомобиль. Какое возмещение предусмотрено?"):
            with self.subTest(question=question):
                self.ask(rules, question=question, clauses=("7.2",), approval=False)
                self.assertIn("имуществу потерпевшего", self.calls[0][1]["question"])

    def test_legacy_quote_omitting_negation_is_not_an_exclusion_heading(self):
        rules = policy_with_pages(TITLE, EXCLUDED, OWN)
        requests = []

        def invoke(messages):
            payload = json.loads(messages[-1].content)
            requests.append(payload)
            draft = {"status": "answered", "answer": GENERAL, "citations": [
                {"index": 1, "quote": "относятся к страховому риску"}, {"index": 2, "quote": OWN},
            ]}
            return SimpleNamespace(content=json.dumps(draft if "passages" in payload else {"approved": True}))

        answer = answer_document_question(rules, ASK, SimpleNamespace(invoke=invoke), reference_only=True)
        self.assertEqual(answer["status"], "insufficient_evidence")
        self.assertEqual(len(requests), 1)

    def test_unrelated_duplicate_parent_cannot_supply_a_negative_heading(self):
        rules = policy_with_pages(TITLE, EXCLUDED, OWN, EXCLUDED, OTHER)
        result = self.ask(rules)
        self.assertEqual(result["status"], "insufficient_evidence")
        self.assertIsNone(result["verdict"])

    def test_review_can_still_block_both_clauses_and_no_personal_decision_is_returned(self):
        rules = policy_with_pages(TITLE, EXCLUDED, OWN)
        result = self.ask(rules, clauses=("7.3", "7.3.2"), approval=False)
        self.assertEqual(result["status"], "insufficient_evidence")
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(len(self.calls[1][1]["evidence"]), 2)
        for text in ("Вам выплатят деньги.", "Ремонт будет оплачен.", "В данном случае будет отказано."):
            with self.subTest(text=text):
                reply = self.ask(rules, text=text)
                self.assertEqual(reply["status"], "insufficient_evidence")
                self.assertIsNone(reply["verdict"])

    def test_personal_policy_is_not_routed_to_reference_prompt(self):
        rules = policy_with_pages("Полис ОСАГО", CASE)
        self.ask(rules, clauses=("7.2",), reference=False, approval=False)
        self.assertEqual(self.calls[0][1]["question"], ASK)
