import hashlib
import json
from pathlib import Path
import subprocess
import sys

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

    def invoke(identifier, payload):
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


def test_cli_rechecks_saved_responses_without_agent_or_credentials(tmp_path):
    cases = [{"id": name, "event": "theft", "facts": name, "expected": "выплата"}
             for name in ("saved", "missing")]
    prepared = {"review_version": "draft", "integration_commit": "test", "cases": [
        {"id": case["id"], "input": {
            "event_id": case["event"], "facts": case["facts"], "clauses": [],
            "status": "ready",
        }} for case in cases
    ]}
    inputs = tmp_path / "inputs.json"
    inputs.write_text(json.dumps(prepared), encoding="utf-8")
    responses = {
        "inputs_sha256": hashlib.sha256(inputs.read_bytes()).hexdigest(),
        "cases": [{"id": "saved", "expected": "отказ",
                   "result": {"status": "decided", "verdict": {"outcome": "payout"}}}],
    }
    for name, value in (("cases", {"version": "draft", "cases": cases}),
                        ("responses", responses)):
        (tmp_path / f"{name}.json").write_text(json.dumps(value), encoding="utf-8")
    script = Path(__file__).resolve().parents[1] / "run_k5_cases.py"
    output = tmp_path / "output.json"
    command = [
        sys.executable, str(script), "--cases", str(tmp_path / "cases.json"),
        "--inputs", str(inputs), "--responses", str(tmp_path / "responses.json"),
        "--output", str(output),
    ]
    result = subprocess.run(command, capture_output=True)
    assert result.returncode == 1, result.stderr
    report = json.loads(output.read_text(encoding="utf-8"))
    assert (report["matched"], report["mismatched"], report["errors"]) == (1, 1, 1)
    assert report["cases"][1]["error"] == "saved agent response is missing"

    inputs.write_bytes(inputs.read_bytes() + b"\n")
    result = subprocess.run(command, capture_output=True)
    assert result.returncode == 2
    assert b"different prepared inputs" in result.stderr
