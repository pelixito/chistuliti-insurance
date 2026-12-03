import json

import pytest

from policy_analysis.quality.agent_compare import compare_runs, read_run


def item(name, match, status, message=None, verdict=None):
    return {"case": name, "expected": {"status": "decided", "outcome": "payout", "clause_index": 0}, "match": match, "result": {"status": status, "message": message, "verdict": verdict}}


def test_compare_preserves_explanations_and_counts():
    a = item("угон", True, "insufficient_evidence", "Нет условий об угоне")
    b = item("угон", False, "insufficient_evidence", "Неизвестен тип события")
    compared = compare_runs([[a], [b]])
    assert compared[0]["matches"] == 1 and compared[0]["total"] == 2
    assert [run["explanation"] for run in compared[0]["runs"]] == ["Нет условий об угоне", "Неизвестен тип события"]


def test_rejects_missing_or_duplicate_cases_and_invalid_result():
    a = item("a", True, "decided", verdict={"reason": "Причина"})
    b = item("b", True, "insufficient_evidence", "Данных нет")
    for runs in [[], [[a, a]], [[a], [b]], [[{**a, "match": "true"}]], [[item("a", True, "decided", verdict=None)]]]:
        with pytest.raises(ValueError):
            compare_runs(runs)
    with pytest.raises(ValueError):
        compare_runs([[a], [{**a, "expected": {"status": "insufficient_evidence"}}]])


def test_read_run_rejects_unexpected_or_empty_output(tmp_path):
    path = tmp_path / "run.txt"
    good = item("угон", True, "insufficient_evidence", "Нет условий")
    path.write_text(json.dumps(good, ensure_ascii=False) + "\nСовпадение всех сценариев: да\n", encoding="utf-8")
    assert read_run(path) == [good]
    path.write_text("unexpected output\n", encoding="utf-8")
    with pytest.raises(ValueError):
        read_run(path)
