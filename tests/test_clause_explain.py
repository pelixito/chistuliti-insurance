import json
from pathlib import Path

import pytest

from policy_analysis.agent.clause_explain import explain_clause, explain_clauses


CLAUSE = {"kind": "exclusion", "quote": "Естественный износ не покрывается.", "source": {"page": 2, "clause_number": "3.1"}}


class Model:
    def __init__(self, value):
        self.value = value
        self.calls = 0

    def invoke(self, messages):
        self.calls += 1
        if isinstance(self.value, Exception):
            raise self.value
        return type("Response", (), {"content": self.value})()


def test_explanation_and_evidence_copied_from_input():
    model = Model(json.dumps({"explanation": "Повреждение из-за износа не оплачивается.", "quote": "Выдуманная цитата"}, ensure_ascii=False))
    result = explain_clause(CLAUSE, model)
    assert result == {"status": "ok", "explanation": "Повреждение из-за износа не оплачивается.", "quote": CLAUSE["quote"], "source": CLAUSE["source"], "message": None}
    assert model.calls == 1


def test_deductible_examples_preserve_calculation_and_evidence_without_model():
    path = Path(__file__).resolve().parents[1] / "examples" / "explain-deductible.json"
    clauses = json.loads(path.read_text(encoding="utf-8"))["clauses"]
    model = Model(RuntimeError("Модель не должна вызываться"))

    report = explain_clauses(clauses, model)

    assert report["status"] == "ok"
    assert model.calls == 0
    amount, rule = report["items"]
    assert amount["explanation"] == "Франшиза составляет 12 000 ₽. В этом пункте не сказано, как её применяют."
    assert rule["explanation"] == (
        "Если рассчитанное страховое возмещение больше 12 000 ₽, "
        "из него вычитают 12 000 ₽. При возмещении 12 000 ₽ или меньше выплаты нет."
    )
    for item, clause in zip(report["items"], clauses):
        assert item["quote"] == clause["quote"]
        assert item["source"] == clause["source"]


def test_different_deductible_thresholds_are_not_collapsed():
    clause = {
        **CLAUSE,
        "kind": "limit",
        "quote": (
            "Франшиза составляет 12 000 рублей. Если рассчитанное страховое возмещение превышает 15 000 рублей, "
            "из него вычитают сумму франшизы. Если возмещение не превышает 15 000 рублей, выплата не производится."
        ),
    }
    model = Model('{"explanation":"Порог 15 000 ₽, франшиза 12 000 ₽."}')
    assert explain_clause(clause, model)["explanation"] == "Порог 15 000 ₽, франшиза 12 000 ₽."
    assert model.calls == 1


@pytest.mark.parametrize("value", ["не JSON", "[]", '{"explanation":""}', '{"explanation":null}', RuntimeError("PRIVATE_SECRET_123")])
def test_invalid_model_answer_is_safe(value):
    result = explain_clause(CLAUSE, Model(value))
    assert result["status"] == "error" and result["explanation"] is None
    assert "quote" not in result and "source" not in result
    assert "PRIVATE_SECRET_123" not in result["message"]


@pytest.mark.parametrize("clause", [None, {}, {**CLAUSE, "kind": "other"}, {**CLAUSE, "quote": " "}, {**CLAUSE, "source": {"page": True, "clause_number": None}}, {**CLAUSE, "source": {"page": 2}}, {**CLAUSE, "source": {"page": 2, "clause_number": 4}}])
def test_bad_input_never_reaches_model(clause):
    model = Model("{}")
    with pytest.raises(ValueError):
        explain_clause(clause, model)
    assert model.calls == 0


def test_unnumbered_clause_is_supported():
    clause = {**CLAUSE, "kind": "limit", "source": {"page": 1, "clause_number": None}}
    result = explain_clause(clause, Model('{"explanation":"Максимальная сумма указана в условии."}'))
    assert result["source"]["clause_number"] is None


def test_explain_many_preserves_order_and_handles_partial_failure():
    second = {"kind": "coverage", "quote": "Покрывается ущерб от града.", "source": {"page": 1, "clause_number": "2.1"}}

    class SequenceModel:
        def __init__(self):
            self.calls = 0

        def invoke(self, messages):
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("PRIVATE_SECRET_123")
            return type("Response", (), {"content": '{"explanation":"Ущерб от града покрывается."}'})()

    model = SequenceModel()
    result = explain_clauses([CLAUSE, second], model)
    assert result["status"] == "partial_error" and len(result["items"]) == 2
    assert result["items"][0]["status"] == "error" and "PRIVATE_SECRET_123" not in result["items"][0]["message"]
    assert result["items"][1]["quote"] == second["quote"] and result["items"][1]["source"] == second["source"]
    assert model.calls == 2


def test_explain_many_validates_all_before_calling_model():
    for clauses in [[], None, [CLAUSE, {"kind": "other"}]]:
        model = Model('{"explanation":"текст"}')
        with pytest.raises(ValueError):
            explain_clauses(clauses, model)
        assert model.calls == 0


def test_explain_many_all_successful():
    result = explain_clauses([CLAUSE, CLAUSE], Model('{"explanation":"Износ не покрывается."}'))
    assert result["status"] == "ok" and len(result["items"]) == 2
