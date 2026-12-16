"""Вопросы о прямо исключённых исследованиях, без сети."""
import unittest
from unittest.mock import patch

from policy_analysis.document_questions import _excluded_exam, answer_document_question
from test_agent_profile_review import Reviewer
from test_retrieval import policy_with_pages


HEADER = "2. Программа ДМС не включает следующие медицинские услуги:"
LIST = HEADER + "\n- анализы;\n- сложные методы: магнитно-резонансная томография, компьютерная томография."


class ExamScope(unittest.TestCase):
    def test_request_for_previous_results_is_not_a_coverage_clause(self):
        policy = policy_with_pages(LIST)
        request = ("Результаты лабораторных исследований и диагностических обследований "
                   "(в том числе: УЗИ; магнитно-резонансная томография) "
                   "(представляется в отношении застрахованного лица);")
        for text, expected in ((request, True), (request + " МРТ входит в покрытие.", False),
                               ("МРТ оплачивается по согласованию.", False),
                               (request.replace("УЗИ;", "МРТ оплачивается;"), False)):
            self.assertEqual(bool(_excluded_exam(policy, policy_with_pages(text), "Оплатят МРТ?")), expected)

    def ask(self, pages=(LIST,), question="Назначили МРТ. Это входит в программу?", approved=True):
        policy = policy_with_pages("1. Полис ДМС.", *pages)
        model = Reviewer({"approved": approved}, {"approved": False})
        with patch("policy_analysis.document_questions.ranked_rule_fragments", return_value={}):
            result = answer_document_question(policy, question, model, mode="case")
        return result, model.requests

    def test_explicit_list_requires_condition_and_review(self):
        for question, term in (("Как согласовать МРТ?", "магнитно-резонансная томография"),
                               ("Оплатят КТ?", "компьютерная томография")):
            reply, calls = self.ask(question=question)
            self.assertEqual(reply["status"], "answered")
            self.assertIsNone(reply["verdict"])
            self.assertEqual(len(calls), 1)
            self.assertEqual(calls[0]["scope"], "document")
            self.assertIn(term, reply["message"].lower())
            citation, = reply["citations"]
            self.assertEqual(citation["source"]["page"], 2)
            self.assertIn(HEADER, citation["quote"])
            self.assertIn(term, citation["quote"])
            self.assertIn(citation["quote"], LIST)
        self.assertEqual(self.ask(approved=False)[0]["status"], "insufficient_evidence")

    def test_ambiguous_or_conditional_list_keeps_normal_question_route(self):
        for pages in ((LIST.replace("не включает", "включает"),),
                      (LIST + " Кроме обследований по направлению.",),
                      (LIST, "3. По направлению МРТ проводится бесплатно."),
                      (LIST, "4. Особые условия. Список исключений отменяется."),
                      (LIST.replace("магнитно-резонансная томография", "рентгенография"),)):
            with self.subTest(pages=pages):
                result, calls = self.ask(pages)
                self.assertIn("passages", calls[0])
                self.assertIsNone(result["verdict"])
        for question in ("МРТ и КТ оплатят?", "Что стоит проверить в полисе?", "МРТ и приём терапевта?"):
            self.assertIn("passages", self.ask(question=question)[1][0])
