import json
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

import pytest

from policy_cli import main as run_policy_cli
from quote_verification import verify_quote
from verdict_agent import run_agent


CLAUSES = [
    {"kind": "coverage", "quote": "Покрывается ущерб от града. Лимит выплаты 100 000 руб. Франшиза 15 000 руб.", "source": {"page": 1, "clause_number": "2.1"}, "limit_rub": 100000, "deductible_rub": 15000},
    {"kind": "exclusion", "quote": "Естественный износ не покрывается.", "source": {"page": 1, "clause_number": "3.1"}, "limit_rub": None, "deductible_rub": None},
]


class FakeModel:
    def __init__(self, response):
        self.response = response

    def invoke(self, messages):
        if isinstance(self.response, Exception):
            raise self.response
        if "проверка фактов" in messages[0].content.lower():
            outcome = json.loads(self.response)["outcome"]
            facts = [{"clause_index": c["index"], "fact": "Проверено", "status": "confirmed"
                      if (c["kind"] == "exclusion") == (outcome == "denied") else "refuted"}
                     for c in json.loads(messages[1].content)["clauses"]]
            return SimpleNamespace(content=json.dumps({"facts": facts, "reason": "Проверено"}))
        return type("Response", (), {"content": self.response})()


def response(status, outcome=None, index=None, reason="Объяснение"):
    return json.dumps({"status": status, "outcome": outcome, "clause_index": index, "reason": reason})


def test_payout_copies_evidence():
    result = run_agent("hail", "Град повредил автомобиль", CLAUSES, FakeModel(response("decided", "payout", 0)))
    assert result["verdict"]["quote"] == CLAUSES[0]["quote"]
    assert result["verdict"]["source"] == CLAUSES[0]["source"]
    assert result["verdict"]["limit_rub"] == 100000


def test_checked_facts_bypass_model_fact_check():
    required = [{"fact": "Град повредил автомобиль", "status": "confirmed"}]

    class VerdictOnlyModel:
        calls = 0

        def invoke(self, messages):
            self.calls += 1
            assert self.calls == 1
            assert json.loads(messages[1].content)["required_facts"] == required
            return type("Response", (), {"content": response("decided", "payout", 0)})()

    model = VerdictOnlyModel()
    result = run_agent("hail", "Град.", CLAUSES, model, required_facts=required)
    assert result["status"] == "decided"
    assert model.calls == 1


def test_required_unknown_fact_prevents_any_model_call():
    model = FakeModel(AssertionError())
    required = [{"fact": "Ущерб выше франшизы", "status": "unknown"}]
    result = run_agent("hail", "Размер ущерба неизвестен.", CLAUSES, model, required_facts=required)
    assert result == {
        "status": "insufficient_evidence",
        "verdict": None,
        "message": "Неизвестны необходимые факты: Ущерб выше франшизы",
    }


@pytest.mark.parametrize("required", [[], [{"fact": "Град", "status": "maybe"}], [
    {"fact": "Град", "status": "confirmed"}, {"fact": " град ", "status": "refuted"},
]])
def test_invalid_required_facts_are_rejected(required):
    with pytest.raises(ValueError):
        run_agent("hail", "Град.", CLAUSES, FakeModel(AssertionError()), required_facts=required)


def test_agent_payout_cites_original_pdf_page(capsys):
    pdf = Path(__file__).resolve().parents[1] / "examples" / "demo-policy.pdf"
    assert run_policy_cli([str(pdf), "hail"]) == 0
    extracted = json.loads(capsys.readouterr().out)

    facts = "Град повредил застрахованный автомобиль. Ущерб выше франшизы, условия обращения выполнены."
    result = run_agent("hail", facts, extracted["clauses"], FakeModel(response("decided", "payout", 0)))

    assert result["status"] == "decided"
    verdict = result["verdict"]
    assert verdict["outcome"] == "payout"
    assert verdict["source"] == {"page": 1, "clause_number": "2.1"}
    assert verdict["limit_rub"] == 100000
    assert verdict["deductible_rub"] == 15000

    document_id = sha256(pdf.read_bytes()).hexdigest()
    policy = {
        "document_id": document_id,
        "pages": [{"page_number": page["page"], "text": page["text"]} for page in extracted["policy"]["pages"]],
    }
    source = {"document_id": document_id, "page_number": verdict["source"]["page"]}
    assert extracted["policy"]["source_file"] == pdf.name
    assert verdict["quote"] == "Покрывается ущерб от града. Лимит выплаты 100 000 руб. Франшиза 15 000 руб."
    assert verify_quote(policy, verdict["quote"], source)


def test_exclusion_and_uncertain():
    denied = run_agent("wear", "Износ", CLAUSES, FakeModel(response("decided", "denied", 1)))
    assert denied["verdict"]["outcome"] == "denied"
    assert denied["verdict"]["quote"] == CLAUSES[1]["quote"]
    unknown = run_agent("theft", "Угон", CLAUSES, FakeModel(response("insufficient_evidence")))
    assert unknown["status"] == "insufficient_evidence" and unknown["verdict"] is None


def test_demo_02_preserves_reason_without_verdict():
    reason = "Размер ущерба по отношению к франшизе неизвестен."
    result = run_agent(
        "hail", "Град подтверждён, размер ущерба неизвестен.", CLAUSES,
        FakeModel(response("insufficient_evidence", None, 0, reason)),
    )
    assert result == {"status": "insufficient_evidence", "verdict": None, "message": reason}


@pytest.mark.parametrize("outcome,index", [("payout", 0), (None, False), (None, "0"), (None, 1)])
def test_insufficient_evidence_rejects_other_conflicting_fields(outcome, index):
    result = run_agent(
        "hail", "Размер ущерба неизвестен.", CLAUSES,
        FakeModel(response("insufficient_evidence", outcome, index)),
    )
    assert result["status"] == "error" and result["verdict"] is None


def test_invalid_or_unavailable_model_has_no_verdict():
    for model in [FakeModel("не JSON"), FakeModel(response("decided", "payout", 99)), FakeModel(RuntimeError("secret"))]:
        result = run_agent("hail", "Град", CLAUSES, model)
        assert result["status"] == "error" and result["verdict"] is None
        assert "secret" not in result["message"]


def test_denial_must_cite_exclusion_and_payout_coverage():
    result = run_agent("hail", "Град", CLAUSES, FakeModel(response("decided", "payout", 1)))
    assert result["status"] == "error" and result["verdict"] is None


def test_missing_source_is_not_accepted():
    bad_clause = {**CLAUSES[0], "source": {"page": 0}}
    with pytest.raises(ValueError):
        run_agent("hail", "Град", [bad_clause], None)


def test_model_receives_instruction_about_missing_facts():
    class InspectModel:
        def invoke(self, messages):
            instruction = messages[0].content
            assert "Неизвестный факт нельзя считать ни подтверждённым, ни опровергнутым" in instruction
            assert "insufficient_evidence" in instruction
            return type("Response", (), {"content": response("insufficient_evidence")})()

    assert run_agent("hail", "Неизвестны важные факты", CLAUSES, InspectModel())["status"] == "insufficient_evidence"


def test_unknown_fact_blocks_verdict_and_invalid_check_returns_error():
    class TwoResponses:
        def __init__(self, check):
            self.check = check
            self.calls = 0

        def invoke(self, messages):
            self.calls += 1
            content = response("decided", "payout", 0) if self.calls == 1 else self.check
            return type("Response", (), {"content": content})()

    unknown = json.dumps({"facts": [{"clause_index": 0, "fact": "Состояние водителя", "status": "unknown"}], "reason": "Состояние водителя неизвестно"}, ensure_ascii=False)
    result = run_agent("hail", "Состояние неизвестно", CLAUSES[:1], TwoResponses(unknown))
    assert result["status"] == "insufficient_evidence" and result["verdict"] is None
    assert "Состояние водителя" in result["message"]
    for bad in ["не JSON", json.dumps({"facts": [], "reason": "ok"}), json.dumps({"facts": [{"fact": "x", "status": "maybe"}], "reason": "ok"})]:
        result = run_agent("hail", "факты", CLAUSES, TwoResponses(bad))
        assert result["status"] == "error" and result["verdict"] is None


def test_diagnostics_identify_stage_without_model_content():
    secret = "PRIVATE_SECRET_123"
    invalid = run_agent("hail", "факты", CLAUSES, FakeModel(secret))
    assert invalid["status"] == "error" and "вердикта" in invalid["message"]
    assert "JSON" in invalid["message"] and secret not in invalid["message"]
    unavailable = run_agent("hail", "факты", CLAUSES, FakeModel(RuntimeError(secret)))
    assert "запрос" in unavailable["message"].lower() and secret not in unavailable["message"]

    class BrokenSecondCall:
        def __init__(self, fail):
            self.calls = 0
            self.fail = fail

        def invoke(self, messages):
            self.calls += 1
            if self.calls == 1:
                return type("Response", (), {"content": response("decided", "payout", 0)})()
            if self.fail:
                raise RuntimeError(secret)
            return type("Response", (), {"content": secret})()

    for fail, word in [(True, "запрос"), (False, "JSON")]:
        result = run_agent("hail", "факты", CLAUSES, BrokenSecondCall(fail))
        assert result["status"] == "error" and result["verdict"] is None
        assert "факт" in result["message"].lower() and word.lower() in result["message"].lower()
        assert secret not in result["message"]


def test_russian_fact_statuses_and_unknown_labels():
    class Model:
        def __init__(self, status):
            self.status = status
            self.calls = 0

        def invoke(self, messages):
            self.calls += 1
            content = response("decided", "payout", 0) if self.calls == 1 else json.dumps({"facts": [{"clause_index": 0, "fact": "Важный факт", "status": self.status}], "reason": "Объяснение"}, ensure_ascii=False)
            return type("Response", (), {"content": content})()

    for label, expected in [("подтверждено", "decided"), ("опровергнуто", "error"), ("неизвестно", "insufficient_evidence"), ("возможно", "error")]:
        assert run_agent("hail", "факты", CLAUSES[:1], Model(label))["status"] == expected


def test_insufficient_evidence_in_outcome_never_creates_verdict():
    raw = response("decided", "insufficient_evidence", None, "Неизвестны факты")
    result = run_agent("hail", "факты", CLAUSES, FakeModel(raw))
    assert result == {"status": "insufficient_evidence", "verdict": None, "message": "Неизвестны факты"}
    for data in [
        {"status": "decided", "outcome": "insufficient_evidence", "clause_index": 0, "reason": "Причина"},
        {"status": "decided", "outcome": "insufficient_evidence", "reason": "Причина"},
        {"status": "decided", "outcome": "insufficient_evidence", "clause_index": None, "reason": ""},
        {"status": "other", "outcome": "insufficient_evidence", "clause_index": None, "reason": "Причина"},
    ]:
        result = run_agent("hail", "факты", CLAUSES, FakeModel(json.dumps(data)))
        assert result["status"] == "error" and result["verdict"] is None


def test_invalid_fact_status_has_safe_specific_diagnostic():
    class Model:
        def __init__(self, status):
            self.status = status
            self.calls = 0

        def invoke(self, messages):
            self.calls += 1
            content = response("decided", "payout", 0) if self.calls == 1 else json.dumps({"facts": [{"clause_index": 0, "fact": "Факт", "status": self.status}], "reason": "Причина"})
            return type("Response", (), {"content": content})()

    for invalid in ["PRIVATE_SECRET_123", None, True, 1, []]:
        result = run_agent("hail", "факты", CLAUSES, Model(invalid))
        assert result["status"] == "error" and result["verdict"] is None
        assert "статус факта" in result["message"]
        assert "PRIVATE_SECRET_123" not in result["message"]


@pytest.mark.parametrize("coverage,exclusion,proposed,expected", [
    ("confirmed", "confirmed", "payout", "error"),
    ("refuted", "confirmed", "payout", "error"),
    ("unknown", "confirmed", "payout", "error"),
    ("refuted", "refuted", "payout", "error"),
    ("confirmed", "refuted", "denied", "error"),
    ("unknown", "refuted", "payout", "insufficient_evidence"),
    ("confirmed", "confirmed", "denied", "denied"),
    ("unknown", "confirmed", "denied", "denied"),
    ("confirmed", "refuted", "payout", "payout"),
    ("confirmed", "unknown", "payout", "insufficient_evidence"),
])
def test_verdict_agrees_with_clause_applicability(coverage, exclusion, proposed, expected):
    checks = [
        {"clause_index": 1, "fact": "Обстоятельства исключения", "status": exclusion},
        {"clause_index": 0, "fact": "Обстоятельства покрытия", "status": coverage},
    ]
    first = response("decided", proposed, int(proposed == "denied"))
    result = run_agent("hail", "Факты", CLAUSES, CheckedModel(first, checks))
    if expected in ("payout", "denied"):
        verdict = result["verdict"]
        index = int(expected == "denied")
        assert verdict["outcome"] == expected
        assert verdict["source"] == CLAUSES[index]["source"]
        assert verdict["quote"] == CLAUSES[index]["quote"]
    else:
        assert result["status"] == expected and result["verdict"] is None


class CheckedModel:
    def __init__(self, first, checks):
        self.answers = iter([first, json.dumps({"facts": checks, "reason": "Проверено"})])
        self.requests = []

    def invoke(self, messages):
        self.requests.append(messages)
        return SimpleNamespace(content=next(self.answers))


def test_fact_check_specifies_every_required_index_when_a_limit_is_omitted():
    limit = {**CLAUSES[0], "kind": "limit"}
    checks = [
        {"clause_index": 0, "fact": "Покрытие есть.", "status": "confirmed"},
        {"clause_index": 2, "fact": "Износа не было.", "status": "refuted"},
    ]
    model = CheckedModel(response("decided", "payout", 0), checks)

    assert run_agent("hail", "Факты", [CLAUSES[0], limit, CLAUSES[1]], model)["status"] == "decided"

    request = json.loads(model.requests[1][1].content)
    assert request["required_clause_indices"] == [0, 2]
    assert [clause["index"] for clause in request["clauses"]] == request["required_clause_indices"]


@pytest.mark.parametrize("indices", [[0], [0, 0], [0, 2], [0, True], [0, None]])
def test_check_requires_one_assessment_for_each_deciding_clause(indices):
    checks = [{"clause_index": i, "fact": "Проверено", "status": "confirmed"} for i in indices]
    result = run_agent("hail", "Факты", CLAUSES, CheckedModel(response("decided", "payout", 0), checks))
    assert result["status"] == "error" and result["verdict"] is None


@pytest.mark.parametrize("field,value", [
    ("limit_rub", -1), ("deductible_rub", True),
    ("source", {"page": 1, "clause_number": []}), ("kind", "other"),
])
def test_ordinary_agent_validates_even_unselected_clauses_before_requests(field, value):
    with pytest.raises(ValueError):
        run_agent("hail", "Град", [CLAUSES[0], {**CLAUSES[1], field: value}], None)
