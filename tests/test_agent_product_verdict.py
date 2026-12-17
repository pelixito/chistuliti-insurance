"""Формальные решения по конкретным фактам и общим правилам, только локальные документы."""
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from policy_analysis.analysis import analyze
from test_retrieval import policy_with_pages


REG = ("Банк России № 123-П Положение о правилах обязательного страхования "
       "гражданской ответственности владельцев транспортных средств")
CASE = ("8.1. Страховым случаем по договору обязательного страхования является наступление "
        "гражданской ответственности владельца транспортного средства за причинение вреда "
        "жизни, здоровью или имуществу потерпевших.")
HEAD = "8.2. Не относятся к страховому риску по обязательному страхованию случаи:"
OWN = "8.2.1. Причинения водителем вреда управляемому им транспортному средству."
OTHER = "8.2.2. Причинения вреда при использовании иного транспортного средства, чем то, которое указано в договоре."
OSAGO = (REG, CASE, HEAD, OWN, OTHER)
VICTIM = "Мне помяли дверь в ДТП. Ответственность водителя подтверждена, его ОСАГО действует."
SELF = "Я въехал в ограждение. Моё ОСАГО оплатит мой ремонт? Заявляю ремонт своей машины, которой управлял сам."
DMS = "1. Полис ДМС."
EXAM = "2. Программа ДМС не включает следующие медицинские услуги: магнитно-резонансная томография."
XRAY = "3. По назначению врача рентгенологическая диагностика не более 3 раз за период действия программы."
MRI = "Врач назначил МРТ. Мне согласуют обследование? Расширений нет."
VISIT = "4. Лечебно-диагностические приемы врачей: терапевт, офтальмолог."
PROGRAM = "5. Объем услуг. Амбулаторно-поликлиническая помощь при остром заболевании."
ASK_VISIT = ("Заболел, хочу записаться к терапевту. Полис оплачен и действует, клиника и приём согласованы "
             "через сервис, лимит не исчерпан, применимых исключений нет.")


class ProductVerdict(unittest.TestCase):
    def ask(self, pages, facts, review=None, rules=None):
        calls = []
        def invoke(messages):
            if len(calls) == 0:
                value = {"event_id": "document_case"}
            elif json.loads(messages[-1].content).get("scope") == "product_case":
                value = {"supported": True, "conflict": False} if review is None else review
            else:
                value = {"status": "insufficient_evidence"}
            calls.append(messages[-1].content)
            return SimpleNamespace(content=json.dumps(value))

        doc = policy_with_pages(*pages)
        with patch("policy_analysis.analysis.read_uploaded_policy", return_value=doc), patch(
                "policy_analysis.analysis.lookup_link", return_value=None), patch(
                "policy_analysis.analysis.read_linked_rules", return_value=rules), patch(
                "policy_analysis.document_questions.ranked_rule_fragments", return_value={}):
            answer = analyze({"facts": facts, "pdf_base64": "fixture"}, lambda: SimpleNamespace(invoke=invoke),
                             policy_only=rules is None)
        for ref in (answer.get("verdict") or answer).get("citations", []):
            index = ref["source"]["page"] - 1
            text = rules.pages[index].text if ref["source"]["document_kind"] == "rules" else pages[index]
            self.assertIn(ref["quote"], text)
        return answer

    def test_rule_scenario_distinguished_from_actual_policy(self):
        for facts, outcome in ((VICTIM, "payout"), (SELF, "denied"),
                               ("Меня задел водитель. Его полис на другой автомобиль. Можно взыскать ущерб?", "denied")):
            with self.subTest(facts=facts):
                response = self.ask(OSAGO, facts)
                self.assertEqual(response["status"], "decided", response)
                verdict = response["verdict"]
                self.assertEqual(verdict["scope"], "rules_scenario")
                self.assertIn("не проверен", verdict["reason"].lower())
                self.assertEqual(verdict["outcome"], outcome)
                if outcome == "denied":
                    self.assertIn(HEAD, [c["quote"] for c in verdict["citations"]])

    def test_no_blank_policy_or_denial_without_introductory_negation(self):
        for pages, facts in (((REG, OWN), SELF), (("Образец полиса ОСАГО", CASE), VICTIM),
                             (OSAGO, "Что означает ответственность водителя?"),
                             (OSAGO, VICTIM + " Оказалось, полис не действует."),
                             (OSAGO, "Я помял бампер. Возместят?")):
            self.assertIsNone(self.ask(pages, facts)["verdict"])

    def test_concrete_missing_detail_instead_of_abstract_rule(self):
        for pages, facts, word in ((OSAGO, "На стоянке вмятина, причина неизвестна. Поможет ОСАГО?", "причин"),
                                   ((DMS, XRAY), "Назначили рентген. Сколько уже использовано, не знаю.", "сколько")):
            result = self.ask(pages, facts)
            self.assertEqual(result["status"], "insufficient_evidence")
            self.assertIn(word, result["question"].lower())
            self.assertTrue(result["citations"])

    def test_dms_service_is_not_a_cash_promise(self):
        reply = self.ask((DMS, PROGRAM, VISIT), ASK_VISIT)
        self.assertEqual(reply["status"], "decided", reply)
        self.assertEqual(reply["verdict"]["outcome"], "payout")
        self.assertIn("услуг", reply["verdict"]["reason"])
        self.assertEqual(self.ask((DMS, EXAM), MRI)["verdict"]["outcome"], "denied")
        self.assertIsNone(self.ask((DMS, EXAM), "Что такое МРТ?")["verdict"])
        self.assertIsNone(self.ask((DMS, PROGRAM, VISIT), ASK_VISIT + " Полис отменён.")["verdict"])
        self.assertIsNone(self.ask((DMS, EXAM, "3. МРТ входит в покрытие."), MRI)["verdict"])

    def test_requires_strict_review(self):
        for value in ({"supported": True}, {"supported": 1, "conflict": False},
                      {"supported": True, "conflict": True}, {"approved": True},
                      {"supported": True, "conflict": False, "forged": True}):
            self.assertIsNone(self.ask(OSAGO, VICTIM, value)["verdict"])
            self.assertIsNone(self.ask((DMS, EXAM), MRI, value)["verdict"])

    def test_in_kind_service_distinguished_from_reimbursement_rider(self):
        condition = ("7. Страховая выплата производится в натуральной форме. "
                     "Страховщик организует оказание услуг и производит оплату медицинским организациям.")
        refund = ("9. Производится возмещение расходов застрахованного лица на оплату медицинских услуг, "
                  "если это прямо предусмотрено договором страхования.")
        request = ("Сам оплатил приём. Вернут ли деньги? Согласования нет. "
                   "Условия о денежном возмещении нет.")
        result = self.ask((DMS, condition), request, rules=policy_with_pages(refund))
        self.assertEqual(result["verdict"]["outcome"], "denied")
        self.assertEqual([x["source"]["document_kind"] for x in result["verdict"]["citations"]],
                         ["policy", "rules"])
        self.assertIsNone(self.ask((DMS, condition, "8. Денежное возмещение включено."), request)["verdict"])
        self.assertIsNone(self.ask((DMS, condition), request, rules=policy_with_pages(
            "9. Производится возмещение расходов застрахованного лица независимо от согласования."))["verdict"])

    def test_do_not_deny_on_cancellation_if_deadline_met_or_other_service(self):
        item = ("6. Если клиент дважды отменил визит менее чем за 12 часов, сервис вправе "
                "отказать в повторной организации этой услуги.")
        facts = "Дважды отменила согласованный приём. Обе отмены за 3 часа. Отказ на ту же услугу."
        self.assertEqual(self.ask((DMS, item), facts)["verdict"]["outcome"], "denied")
        for variant in (facts.replace("3 часа", "13 часов"), facts.replace("ту же", "другую"),
                        facts.replace("за 3", "не за 3"), facts.replace("Дважды", "Один раз")):
            self.assertIsNone(self.ask((DMS, item), variant)["verdict"])

    def test_new_wording_and_positive_override(self):
        request = ("Нужен приём терапевта, я заболела. Полис действует, взнос внесён. "
                   "Сервис согласовал клинику и приём. Лимит доступен. Исключения не применяются.")
        self.assertEqual(self.ask((DMS, PROGRAM, VISIT), request)["verdict"]["outcome"], "payout")
        for addition in ("6. Приём терапевта не оплачивается.", "7. Особые условия. Приёмы отменены."):
            self.assertIsNone(self.ask((DMS, PROGRAM, VISIT, addition), ASK_VISIT)["verdict"])
        for addition in (" Только выяснилось, что виноват я.", " Полис просрочен.", " Водитель скрылся."):
            self.assertIsNone(self.ask(OSAGO, VICTIM + addition)["verdict"])

    def test_check_specialty_in_actual_list_and_watch_for_addenda(self):
        request = ASK_VISIT.replace("терапевту", "офтальмологу")
        self.assertIn("офтальмолог", self.ask((DMS, PROGRAM, VISIT), request)["verdict"]["reason"])
        for conflict in ("7. Клиника не входит в сеть.", "7. Приёмы офтальмолога исключены из программы."):
            self.assertIsNone(self.ask((DMS, PROGRAM, VISIT, conflict), request)["verdict"])
        self.assertIsNone(self.ask((DMS, PROGRAM, VISIT), request.replace("офтальмологу", "хирургу"))["verdict"])
        self.assertIsNone(self.ask((DMS, PROGRAM, VISIT), request + " Лимит исчерпан.")["verdict"])

    def test_unrelated_or_contradictory_incident_does_not_decide(self):
        for facts in (SELF.replace("Я въехал", "Не я въехал"),
                      VICTIM + " ДТП не было.", VICTIM + " Ответственность пока спорная.",
                      VICTIM + " Автомобиль в полисе не указан."):
            self.assertIsNone(self.ask(OSAGO, facts)["verdict"])
        self.assertIsNone(self.ask((DMS, EXAM), MRI + " МРТ не назначали.")["verdict"])
        self.assertIsNone(self.ask((DMS, EXAM), MRI + " Купил расширение.")["verdict"])
