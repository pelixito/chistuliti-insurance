"""Verify that unusable pilot responses cannot count as correct answers."""

import pytest
from jsonschema import Draft202012Validator


quality_eval = pytest.importorskip("quality_eval")
evaluate = quality_eval.evaluate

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


@pytest.mark.parametrize(("reviewed_gaps", "paired", "delta", "relative"), [
    (["G1", "G2", "G2", "unlisted"], [(True, True), (False, True)], 50, 1),
    (["G2"], [(True, False), (False, True)], 0, 0),
    ([], [(True, False), (False, False)], -50, -1),
])
def test_paired_pilot_reports_gained_and_lost_gaps(reviewed_gaps, paired, delta, relative):
    gold = {"version": "test", "cases": [
        {**GOLD["cases"][0], "gaps": ["G1", "G2"]},
    ]}
    baseline_case = {
        "id": "case", "response": INSUFFICIENT, "exclusions": ["E1"], "gaps": ["G1"],
    }
    inputs = {"gold_version": "test", "configuration": {"rules_version": "test"}}
    baseline = evaluate(
        gold, {**inputs, "cases": [baseline_case]}, VALIDATOR, {}, str, acceptance=False,
    )
    audited = evaluate(
        gold, {**inputs, "cases": [{**baseline_case, "gaps": reviewed_gaps}]},
        VALIDATOR, {}, str, acceptance=False,
    )
    report = quality_eval.compare_modes(baseline, audited, "relative", acceptance=False)

    assert audited["gold_gaps"] == 2
    assert audited["found_gaps"] == sum(after for _, after in paired)
    assert audited["cases"][0]["unexpected_gaps"] == sorted(set(reviewed_gaps) - {"G1", "G2"})
    assert report["paired_gaps"] == [
        {"case_id": "case", "gap": gap, "without_auditor": before, "with_auditor": after}
        for gap, (before, after) in zip(("G1", "G2"), paired)
    ]
    assert report["percentage_points"] == delta
    assert report["relative_uplift"] == relative
    assert report["uplift_target"] == {"status": "unchecked", "reason": "pilot run"}
