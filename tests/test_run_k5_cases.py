import pytest

from run_k5_cases import run_review


def test_review_compares_each_case_and_keeps_missing_conditions():
    cases = [
        {"id": "yes", "event": "theft", "facts": "keys provided", "expected": "выплата"},
        {"id": "no", "event": "theft", "facts": "no rules", "expected": "недостаточно данных"},
        {"id": "error", "event": "wear", "facts": "wear", "expected": "отказ"},
    ]
    prepared = {"review_version": "draft", "cases": [
        {"id": case["id"], "input": {
            "event_id": case["event"], "facts": case["facts"], "clauses": [],
            "status": "insufficient_evidence" if case["id"] == "no" else "ready",
        }} for case in cases
    ]}
    calls = []

    def invoke(payload):
        assert "expected" not in payload
        calls.append(payload["facts"])
        if payload["facts"] == "wear":
            raise RuntimeError("agent failed")
        return {"status": "decided", "verdict": {"outcome": "payout"}}

    report = run_review({"version": "draft", "cases": cases}, prepared, invoke)
    assert calls == ["keys provided", "wear"]
    assert report["matched"] == 2
    assert report["errors"] == 1
    assert report["cases"][1]["stage"] == "k2"
    assert report["cases"][2]["error"] == "agent failed"

    prepared["cases"][0]["input"]["facts"] = "changed"
    calls.clear()
    with pytest.raises(ValueError, match="prepared facts or event differ"):
        run_review({"version": "draft", "cases": cases}, prepared, invoke)
    assert calls == []
