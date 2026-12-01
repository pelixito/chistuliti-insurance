import json

import pytest

from clause_explain import explain_clause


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
