"""Проверка конкретных ограничений на вымышленных договорах без сети."""

import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from policy_analysis.analysis import analyze
from test_retrieval import policy_with_pages


ONE = "1. Не являются страховыми рисками и страховыми случаями:\nа) износ;\nб) убыток в результате ДТП с одним участником;\nв) иные события из правил."
POINTER = "2. Не являются страховыми случаями события, указанные в п.4.3 Правил страхования."
LIMIT = ("3. Событие может быть признано страховым случаем только если оно произошло в период "
         "нахождения ТС в пределах Территории страхования в течение срока действия Полиса.")
REGION = "8. Территория страхования – платные участки автомобильных дорог, находящиеся в"
CONTINUATION = "2\nуправлении оператора.\n- подъездные участки и участки съезда с платного участка автомобильной дороги."
BARRIER = "Врезался в столб. Будет ли выплата?"
OUTSIDE = "Другой автомобиль задел бампер на парковке. Парковка во дворе, вне платного участка, подъезда и съезда."
VERIFIED = {"paid_road": "outside", "approach": "outside", "exit": "outside",
            "restriction": True, "conflict": False}


class Offline:
    def __init__(self, approved=True, status="unknown", territory=None):
        self.calls = []
        self.approved = approved
        self.status = status
        self.territory = territory

    def invoke(self, messages):
        data = json.loads(messages[-1].content)
        self.calls.append(data)
        if data.get("scope") == "territory":
            reply = self.territory if self.territory is not None else {**VERIFIED, "restriction": self.approved}
        elif "required_clause_indices" in data:
            reply = {"facts": [{"clause_index": i, "fact": "Оценка.", "status": self.status,
                                "evidence": data["user_statements"]} for i in data["required_clause_indices"]]}
        else:
            reply = {"decisions": {key: self.approved for key in data["draft"]}}
        return SimpleNamespace(content=json.dumps(reply))


class KaskoConditionsTests(unittest.TestCase):
    def test_barrier_exclusion_requires_count_and_positive_cover_can_pay(self):
        incident = "Врезался в отбойник, произошло ДТП."
        coverage = "2. Страховым случаем является повреждение автомобиля в результате ДТП."
        pending, _ = self.examine(incident, coverage, ONE, status="confirmed")
        self.assertIsNone(pending["verdict"])
        self.assertIn("участник", pending["question"])
        accepted, _ = self.examine(incident, coverage, status="confirmed")
        self.assertEqual(accepted["verdict"]["outcome"], "payout")
        self.assertEqual(accepted["verdict"]["quote"], coverage)
        refused, _ = self.examine(incident, coverage, status="confirmed", approved=False)
        self.assertIsNone(refused["verdict"])
        corrected, _ = self.examine(incident + " Один участник ДТП. Поправка, сведения неверны.", ONE)
        self.assertIsNone(corrected["verdict"])

    def examine(self, facts, *pages, event="accident", turns=(), **options):
        policy = policy_with_pages("Полис КАСКО", *pages)
        model = Offline(**options)
        with patch("policy_analysis.analysis.read_uploaded_policy", return_value=policy):
            answer = analyze({"facts": facts, "event_id": event, "clarifications": list(turns)},
                             lambda: model, policy_only=True)
        for ref in (answer.get("verdict") or answer).get("citations", []):
            self.assertEqual(ref["source"]["document_kind"], "policy")
            self.assertIn(ref["quote"], policy.pages[ref["source"]["page"] - 1].text)
        return answer, model.calls

    def test_obstacle_needs_participant_count_not_finding_fault(self):
        result, _ = self.examine(BARRIER, POINTER, ONE, "4. ДТП не покрывается, если виновник не установлен.")
        self.assertIsNone(result["verdict"])
        self.assertIn("участник", result["question"].lower())
        self.assertIn("ДТП с одним участником", result["citations"][0]["quote"])
        self.assertNotIn("иные события", result["citations"][0]["quote"])
        for answer, outcome in [("Один", "denied"), ("Два", None), ("Не знаю", None)]:
            with self.subTest(answer=answer):
                updated, _ = self.examine(BARRIER, POINTER, ONE,
                                          turns=[{"question": result["question"], "answer": answer}])
                self.assertEqual((updated["verdict"] or {}).get("outcome"), outcome, updated)
                self.assertNotEqual(updated.get("question"), result["question"])

    def test_single_driver_is_not_a_single_participant(self):
        for facts in [BARRIER, "ДТП. Я был один в автомобиле.", "ДТП. Был не один участник.",
                      "ДТП. Возможно, я единственный участник.", "ДТП с одним участником?",
                      "ДТП с одним участником. В ДТП участвовали два автомобиля."]:
            with self.subTest(facts=facts):
                result, _ = self.examine(facts, ONE, status="confirmed")
                self.assertIsNone(result["verdict"], result)

    def test_confirmed_exclusion_requires_an_independent_review(self):
        facts = "Произошло ДТП с одним участником."
        result, calls = self.examine(facts, POINTER, ONE)
        self.assertEqual(result["status"], "decided", result)
        self.assertEqual(result["verdict"]["outcome"], "denied")
        self.assertIn("одним участником", result["verdict"]["quote"])
        self.assertEqual(result["verdict"]["source"]["page"], 3)
        self.assertEqual(len(calls), 2)
        self.assertIn(next(iter(calls[1]["draft"].values()))["evidence"], facts)
        rejected, _ = self.examine(facts, POINTER, ONE, approved=False)
        self.assertIsNone(rejected["verdict"])

    def test_exceptions_and_positive_overrides_cannot_be_dropped(self):
        for condition in (ONE.replace("участником;", "участником, кроме наезда на столб;"),
                          ONE + "\n7. ДТП с одним участником по этому полису покрывается.",
                          POINTER):
            with self.subTest(condition=condition):
                result, _ = self.examine("Произошло ДТП с одним участником.", condition)
                self.assertIsNone(result["verdict"])

    def test_territory_definition_can_cross_a_page_number(self):
        result, calls = self.examine(OUTSIDE, LIMIT, REGION, CONTINUATION, event="parking")
        self.assertEqual(result["status"], "decided", result)
        verdict = result["verdict"]
        self.assertEqual(verdict["outcome"], "denied")
        self.assertIn("территори", verdict["reason"].lower())
        self.assertEqual([q["source"]["page"] for q in verdict["citations"]], [2, 3, 4])
        self.assertIn("только если", verdict["quote"])
        self.assertIn("съезда", verdict["citations"][-1]["quote"])
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["scope"], "territory")
        self.assertEqual(calls[0]["user_statements"], OUTSIDE)
        self.assertEqual(calls[0]["policy_condition"], verdict["quote"])
        self.assertNotIn("restriction", calls[0])
        self.assertEqual(calls[0]["boundaries"], [q["quote"] for q in verdict["citations"][1:]])
        rejected, checks = self.examine(OUTSIDE, LIMIT, REGION, CONTINUATION, event="parking", approved=False)
        self.assertIsNone(rejected["verdict"])
        self.assertIn("территори", rejected["message"])
        self.assertEqual(len(checks), 1)

    def test_plural_key_is_unambiguous_only_if_singular_absent(self):
        alt = {**VERIFIED, "restrictions": True}
        for value in (True, False, "true"):
            reply = {**alt, "restrictions": value}
            del reply["restriction"]
            answer, _ = self.examine(OUTSIDE, LIMIT, REGION, CONTINUATION, event="parking", territory=reply)
            self.assertEqual(bool(answer["verdict"]), value is True)
        answer, _ = self.examine(OUTSIDE, LIMIT, REGION, CONTINUATION, event="parking", territory=alt)
        self.assertIsNone(answer["verdict"])

    def test_review_territory_with_rules_context_without_deciding_fault(self):
        from policy_analysis.agent.kasko_conditions import apply_kasko_conditions
        from policy_analysis.agent.verdict_agent import run_agent
        policy = policy_with_pages("Полис КАСКО", LIMIT, REGION, CONTINUATION)
        clauses = []
        apply_kasko_conditions(policy, clauses, "parking", OUTSIDE)
        other = {**clauses[0], "quote": "Повреждение на парковке при неизвестном виновнике.",
                 "source": {**clauses[0]["source"], "document_kind": "rules"}}
        del other["condition_assessment"]
        model = Offline(approved=False, status="confirmed")
        result = run_agent("parking", OUTSIDE, clauses + [other], model, ask_questions=True)
        self.assertIsNone(result["verdict"])
        self.assertIn("территори", result["message"])
        self.assertNotIn("виновник", result.get("question", "") or "")
        self.assertEqual(len(model.calls), 1)
        self.assertNotIn("draft", model.calls[0])
        self.assertEqual(model.calls[0]["context"][0]["quote"], other["quote"])

    def test_require_complete_independent_location_review(self):
        incomplete = dict(VERIFIED)
        del incomplete["approach"]
        for reply in ({"approved": True}, {"decisions": {"0": True}}, incomplete,
                      {**VERIFIED, "paid_road": "inside"}, {**VERIFIED, "approach": "unknown"},
                      {**VERIFIED, "exit": "inside"}, {**VERIFIED, "conflict": True},
                      {**VERIFIED, "conflict": 0}, {**VERIFIED, "restriction": 1},
                      {**VERIFIED, "approved": False}):
            with self.subTest(reply=reply):
                result, calls = self.examine(OUTSIDE, LIMIT, REGION, CONTINUATION,
                                             event="parking", territory=reply)
                self.assertEqual(len(calls), 1)
                self.assertIsNone(result["verdict"])

    def test_correction_or_other_insured_area_blocks_location_denial(self):
        for suffix, extra in [
                (" Ошибся, парковка входит в территорию страхования.", ""),
                (" Это неверно.", ""),
                (" Столкновение произошло на платной дороге.", ""),
                (" Машина была на участке съезда.", ""),
                ("", "9. В территорию страхования входят и дворовые парковки."),
                ("", "9. Действие полиса расширено на дворы."),
                ("", "9. Территория покрытия расширена на весь город."),
                ("", "9. Территория страхования — все дороги города."),
                ("", "9. Страхование распространяется также на стоянки."),
                ("", "9. Ограничение территории не применяется."),
                ("", "9. Особые условия.\n10. Полис действует также на городских улицах.")]:
            with self.subTest(suffix=suffix, extra=extra):
                pages = [LIMIT, REGION, CONTINUATION] + ([extra] if extra else [])
                result, calls = self.examine(OUTSIDE + suffix, *pages, event="parking")
                self.assertIsNone(result["verdict"])
                self.assertFalse(any(c.get("scope") == "territory" for c in calls))

    def test_territory_requires_all_components_and_unambiguous_description(self):
        for facts, pages in [
            (OUTSIDE.replace(", подъезда и съезда", ""), (LIMIT, REGION, CONTINUATION)),
            (OUTSIDE.replace("вне", "возможно, вне"), (LIMIT, REGION, CONTINUATION)),
            (OUTSIDE.replace("вне", "не вне"), (LIMIT, REGION, CONTINUATION)),
            (OUTSIDE + " ДТП случилось на застрахованном участке.", (LIMIT, REGION, CONTINUATION)),
            (OUTSIDE, (LIMIT, REGION)),
            (OUTSIDE, (REGION, CONTINUATION)),
            (OUTSIDE, (LIMIT, REGION, CONTINUATION + "\n- придомовые парковки.")),
            (OUTSIDE, (LIMIT, REGION, CONTINUATION, "9. Покрытие расширено на дворовые парковки.")),
            (OUTSIDE.replace("Парковка во дворе,", "Не установлено, что парковка во дворе,"), (LIMIT, REGION, CONTINUATION)),
            (OUTSIDE.replace("Парковка во дворе,", "Если парковка во дворе,"), (LIMIT, REGION, CONTINUATION)),
            (OUTSIDE.replace("Парковка во дворе,", "Думаю, парковка во дворе,"), (LIMIT, REGION, CONTINUATION)),
            (OUTSIDE, (LIMIT, REGION, CONTINUATION + " Также включены парковки у дома.")),
            (OUTSIDE, (LIMIT, REGION, CONTINUATION + " Включены все дороги области.")),
        ]:
            with self.subTest(facts=facts, pages=pages):
                result, _ = self.examine(facts, *pages, event="parking")
                self.assertIsNone(result["verdict"], result)

    def test_parking_location_follows_an_independent_observation(self):
        for location in ("На записи видно столкновение, парковка во дворе, вне платного участка, подъезда и съезда.",
                         "Установили место ДТП, столкновение произошло вне территории страхования."):
            with self.subTest(location=location):
                result, calls = self.examine("На парковке задели машину. " + location, LIMIT, REGION,
                                             CONTINUATION, event="parking")
                self.assertEqual(result["status"], "decided", result)
                self.assertEqual(result["verdict"]["outcome"], "denied")
                self.assertEqual(calls[-1]["location"], location)

    def test_other_participants_and_contradictory_answers_do_not_authorize_denial(self):
        for tail in (" Я столкнулся с другой машиной.", " Участвовали 2 автомобиля.",
                     " Было два участника.", " Я не был единственным участником.",
                     " Это был пример.", " Других участников пока не нашли."):
            with self.subTest(tail=tail):
                result, _ = self.examine("ДТП с одним участником." + tail, ONE)
                self.assertIsNone(result["verdict"], result)

    def test_direct_condition_and_later_answers_have_the_same_guards(self):
        condition = "4. ДТП с одним участником не покрывается."
        result, _ = self.examine(BARRIER, condition, status="confirmed")
        self.assertIsNone(result["verdict"])
        self.assertIn("участник", result["question"].lower())
        confirmed, _ = self.examine("Я единственный участник ДТП.", condition)
        self.assertEqual(confirmed["status"], "decided", confirmed)
        self.assertEqual(confirmed["verdict"]["quote"], condition)
        question = result["question"]
        for answer in ("Два", "2", "Не помню"):
            with self.subTest(answer=answer):
                result, _ = self.examine("ДТП с одним участником.", ONE,
                                          turns=[{"question": question, "answer": answer}])
                self.assertIsNone(result["verdict"])
                self.assertNotIn("question", result)

    def test_uncertain_individual_terms_never_support_a_programmatic_denial(self):
        for document in (ONE + " Исключение не применяется при наезде на препятствие.",
                         ONE + "\n7. Особые условия. Все ДТП покрываются.",
                         ONE.replace("Не являются", "Только для другого пакета не являются")):
            with self.subTest(document=document):
                result, _ = self.examine("ДТП с одним участником.", document)
                self.assertIsNone(result["verdict"])

    def test_missing_approach_or_exit_needs_a_location_question(self):
        result, _ = self.examine(OUTSIDE.replace(", подъезда и съезда", ""),
                                 LIMIT, REGION, CONTINUATION, event="parking")
        self.assertIsNone(result["verdict"])
        self.assertIn("съезд", result["question"].lower())
        self.assertIn("подъезд", result["question"].lower())
        self.assertIn("съезда", result["citations"][-1]["quote"])
