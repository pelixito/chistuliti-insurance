"""Run the K3 agent on prepared K5 review cases and compare the outcomes."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from prepare_k5_cases import git_output
from quality_eval import index_cases


OUTCOMES = {"payout": "выплата", "denied": "отказ"}


def decode_outcome(result):
    status = result.get("status")
    verdict = result.get("verdict")
    if status == "insufficient_evidence" and verdict is None:
        return "недостаточно данных"
    if status == "decided" and isinstance(verdict, dict) and verdict.get("outcome") in OUTCOMES:
        return OUTCOMES[verdict["outcome"]]
    raise RuntimeError("agent did not produce a supported outcome")


def run_review(review, prepared, invoke):
    cases = index_cases(review["cases"])
    inputs = index_cases(prepared["cases"])
    if prepared["review_version"] != review["version"] or cases.keys() != inputs.keys():
        raise ValueError("review and prepared input versions or case IDs differ")
    for identifier, case in cases.items():
        payload = inputs[identifier]["input"]
        if (payload["facts"], payload["event_id"]) != (case["facts"], case["event"]):
            raise ValueError(f"{identifier}: prepared facts or event differ")
        if payload["status"] not in ("ready", "insufficient_evidence"):
            raise ValueError(f"{identifier}: unsupported preparation status")

    details = []
    for identifier, case in cases.items():
        payload = inputs[identifier]["input"]
        result = actual = error = None
        ready = payload["status"] == "ready"
        try:
            result = invoke(identifier, payload) if ready else {
                "status": "insufficient_evidence",
                "verdict": None,
                "message": payload.get("message"),
            }
            actual = decode_outcome(result)
        except RuntimeError as failure:
            error = str(failure)
        details.append({
            "id": identifier,
            "stage": "k3" if ready else "k2",
            "expected": case["expected"],
            "actual": actual,
            "matched": actual == case["expected"],
            "error": error,
            "result": result,
        })
    matches = sum(item["matched"] for item in details)
    return {
        "evaluation": "draft_review",
        "version": review["version"],
        "matched": matches,
        "mismatched": len(details) - matches,
        "errors": sum(item["error"] is not None for item in details),
        "cases": details,
    }


def invoke_agent(payload, directory):
    bridge = (
        "import json, sys; from pathlib import Path; "
        "from policy_analysis.agent_bridge import run_k3; "
        "data = json.loads(Path(sys.argv[1]).read_bytes()); "
        "print(json.dumps(run_k3(data, Path.cwd())))"
    )
    with TemporaryDirectory(prefix="chistuliti-k5-agent-") as temp:
        path = Path(temp) / "input.json"
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        try:
            process = subprocess.run(
                [sys.executable, "-X", "utf8", "-c", bridge, str(path)],
                cwd=directory, capture_output=True, encoding="utf-8", timeout=200,
            )
        except subprocess.TimeoutExpired as error:
            raise RuntimeError("agent request timed out") from error
    if process.returncode:
        raise RuntimeError(f"K2-to-K3 bridge exited with code {process.returncode}")
    try:
        result = json.loads(process.stdout)
    except ValueError as error:
        raise RuntimeError("bridge did not return valid JSON") from error
    if not isinstance(result, dict):
        raise RuntimeError("bridge did not return a JSON object")
    return result


def saved_response(responses, identifier):
    row = responses.get(identifier)
    if row is None:
        raise RuntimeError("saved agent response is missing")
    if row.get("error"):
        raise RuntimeError("saved agent run ended with an error")
    if not isinstance(row.get("result"), dict):
        raise RuntimeError("saved agent response must be a JSON object")
    return row["result"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=Path, default=Path("examples/k5/review-cases.json"))
    parser.add_argument("--inputs", type=Path, required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--integration-dir", type=Path)
    mode.add_argument("--responses", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        review = json.loads(args.cases.read_bytes())
        raw_inputs = args.inputs.read_bytes()
        inputs_sha256 = hashlib.sha256(raw_inputs).hexdigest()
        prepared = json.loads(raw_inputs)
        if args.responses:
            saved = json.loads(args.responses.read_bytes())
            if saved["inputs_sha256"] != inputs_sha256:
                raise ValueError("saved responses were produced from different prepared inputs")
            responses = index_cases(saved["cases"])
            if responses.keys() - index_cases(prepared["cases"]).keys():
                raise ValueError("saved responses contain unknown case IDs")
            report = run_review(
                review, prepared, lambda identifier, payload: saved_response(responses, identifier)
            )
        else:
            directory = args.integration_dir.resolve(strict=True)
            if not (directory / "agent_cli.py").is_file():
                raise ValueError("integration directory must contain agent_cli.py")
            integration_commit = git_output(directory, "rev-parse", "HEAD").decode().strip()
            if integration_commit != prepared["integration_commit"]:
                raise ValueError("inputs were prepared on a different integration commit")
            if any(case["input"]["status"] == "ready" for case in prepared["cases"]):
                if not os.getenv("GIGACHAT_CREDENTIALS") and not (directory / ".env").is_file():
                    raise ValueError("GigaChat access is not configured in the environment or .env")
            report = run_review(
                review, prepared, lambda identifier, payload: invoke_agent(payload, directory)
            )
        report["preparation_commit"] = prepared.get("integration_commit")
        report["inputs_sha256"] = inputs_sha256
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                               encoding="utf-8")
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        parser.exit(2, f"K5 review: {error}\n")
    print(f"Matched {report['matched']} of {len(report['cases'])} draft cases.")
    return 1 if report["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
