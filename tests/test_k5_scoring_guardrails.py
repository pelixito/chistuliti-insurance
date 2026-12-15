"""Verify that unusable pilot responses cannot count as correct answers."""

import pytest
from jsonschema import Draft202012Validator


evaluate = pytest.importorskip("quality_eval").evaluate

VALIDATOR = Draft202012Validator({
    "type": "object",
    "required": ["policy", "clauses", "verdict"],
    "properties": {"verdict": {"type": "null"}},
})
GOLD = {
    "version": "test",
    "cases": [{"id": "case", "decision": None, "exclusions": ["E1"], "gaps": ["G1"]}],
}
INSUFFICIENT = {"policy": {}, "clauses": [], "verdict": None}


@pytest.mark.parametrize(("actual", "reason"), [
    ({}, "missing_response"),
    ({"response": {"policy": {}, "clauses": []}}, "invalid_response"),
    ({"response": INSUFFICIENT, "error": "timeout"}, "run_error"),
])
def test_missing_or_unusable_verdict_does_not_match_expected_uncertainty(actual, reason):
    run = {"gold_version": "test", "cases": [
        {"id": "case", "exclusions": ["E1"], "gaps": ["G1"], **actual},
    ]}
    report = evaluate(GOLD, run, VALIDATOR, {}, str, acceptance=False)
    assert (report["matched"], report["mismatched"]) == (0, 1)
    assert (report["tp"], report["fp"], report["fn"]) == (0, 0, 1)
    assert report["gap_recall"] is None
    assert report["cases"][0]["verdict_error"] == reason
    assert report["cases"][0]["unscored_gaps"] == ["G1"]


def test_valid_uncertainty_scores_and_pilot_does_not_pass_acceptance_thresholds():
    run = {"gold_version": "test", "cases": [
        {"id": "case", "response": INSUFFICIENT, "exclusions": ["E1"], "gaps": ["G1"]},
    ]}
    report = evaluate(GOLD, run, VALIDATOR, {}, str, acceptance=False)
    assert (report["matched"], report["mismatched"]) == (1, 0)
    assert (report["agreement"], report["precision"], report["gap_recall"]) == (1, 1, 1)
    for metric in ("agreement_target", "precision_target"):
        assert report[metric] == {"status": "unchecked", "reason": "pilot run"}


@pytest.mark.parametrize(("version", "ids", "message"), [
    ("stale", ["case"], "different gold version"),
    ("test", ["case", "case"], "duplicate case id"),
    ("test", ["unknown"], "unknown run case ids"),
])
def test_scoring_rejects_runs_that_cannot_be_aligned_with_gold(version, ids, message):
    run = {"gold_version": version, "cases": [{"id": case_id} for case_id in ids]}
    with pytest.raises(ValueError, match=message):
        evaluate(GOLD, run, VALIDATOR, {}, str, acceptance=False)
