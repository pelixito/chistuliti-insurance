from agent_check import compare_result


CLAUSE = {"kind": "exclusion", "quote": "Износ не покрывается.", "source": {"page": 1, "clause_number": "3.1"}, "limit_rub": None, "deductible_rub": None}
CASE = {"clauses": [CLAUSE], "expected": {"status": "decided", "outcome": "denied", "clause_index": 0}}
VERDICT = {"outcome": "denied", "reason": "Износ исключён.", **{k: CLAUSE[k] for k in ("quote", "source", "limit_rub", "deductible_rub")}}


def test_compare_checks_complete_evidence():
    result = {"status": "decided", "verdict": VERDICT, "message": None}
    assert compare_result(CASE, result) == []
    for field, value in [("quote", "Другая цитата"), ("source", {"page": 2, "clause_number": "3.1"}), ("limit_rub", 1), ("reason", "")]:
        altered = {**result, "verdict": {**VERDICT, field: value}}
        assert compare_result(CASE, altered), field


def test_compare_unknown_and_service_error():
    case = {"clauses": [], "expected": {"status": "insufficient_evidence", "outcome": None, "clause_index": None}}
    assert compare_result(case, {"status": "insufficient_evidence", "verdict": None, "message": "Недостаточно данных."}) == []
    assert compare_result(case, {"status": "error", "verdict": None, "message": "Ошибка."})
    assert compare_result(case, {"status": "insufficient_evidence", "verdict": None, "message": ""})
