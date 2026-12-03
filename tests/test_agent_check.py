import json
import sys

import pytest

import agent_check
import agent_cli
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


@pytest.mark.parametrize("text_only", [False, True])
def test_agent_check_mode_uses_same_cases_and_expectations(monkeypatch, capsys, text_only):
    seen = []
    model_options = []

    def create_client(**kwargs):
        model_options.append(kwargs)
        return object()

    def run_agent(event_id, facts, clauses, model, *, required_facts):
        seen.append(required_facts)
        return {"status": "insufficient_evidence", "verdict": None, "message": "Учебный результат."}

    args = ["agent_check", "--text-only"] if text_only else ["agent_check"]
    monkeypatch.setattr(sys, "argv", args)
    monkeypatch.setenv("GIGACHAT_CREDENTIALS", "test-key")
    monkeypatch.setenv("GIGACHAT_MODEL", "GigaChat-2-Max")
    monkeypatch.setattr(agent_check, "load_dotenv", lambda path: None)
    monkeypatch.setattr(agent_cli, "GigaChat", create_client)
    monkeypatch.setattr(agent_check, "run_agent", run_agent)

    assert agent_check.main() == 1
    assert [options["model"] for options in model_options] == ["GigaChat-2-Max"]

    records = [json.loads(line) for line in capsys.readouterr().out.splitlines()[:-1]]
    cases = json.loads((agent_check.ROOT / "examples/agent-check/cases.json").read_text(encoding="utf-8"))
    assert [(record["case"], record["expected"]) for record in records] == [
        (case["name"], case["expected"]) for case in cases
    ]
    assert seen == [None if text_only else case.get("required_facts") for case in cases]
    assert [record["facts_mode"] for record in records] == [
        "text" if facts is None else "structured" for facts in seen
    ]
