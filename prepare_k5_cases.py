"""Prepare local K2 inputs for the K5 review cases without calling GigaChat."""

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory

from quality_eval import index_cases


def git_output(repository, *arguments):
    return subprocess.check_output(["git", "-C", str(repository), *arguments])


def prepare(review, repository, integration):
    cases = index_cases(review["cases"])
    integration_commit = git_output(integration, "rev-parse", "HEAD").decode().strip()
    recorded_sources = {}
    registry = {}
    with TemporaryDirectory(prefix="chistuliti-k5-inputs-") as directory:
        folder = Path(directory)
        for identifier, source in review["sources"].items():
            if not re.fullmatch(r"[a-z0-9-]+", identifier):
                raise ValueError(f"invalid source ID: {identifier!r}")
            commit = source["commit"]
            if not re.fullmatch(r"[0-9a-f]{7,40}", commit):
                raise ValueError(f"{identifier}: expected a Git commit hash")
            blob = source.get("blob")
            if blob is None:
                pdf = git_output(repository, "show", f"{commit}:{source['path']}")
            else:
                if not isinstance(blob, str) or not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", blob):
                    raise ValueError(f"{identifier}: expected a Git blob hash")
                pdf = git_output(repository, "cat-file", "blob", blob)
            filename = f"{identifier}.pdf"
            (folder / filename).write_bytes(pdf)
            registry[identifier] = {
                "source": filename,
                "insurer": source["insurer"],
                "insurance_type": "kasko",
                "kind": source["kind"],
                "edition": source["edition"],
                **({"rules": source["rules"]} if "rules" in source else {}),
            }
            recorded_sources[identifier] = {
                "commit": commit,
                "path": source["path"],
                "sha256": hashlib.sha256(pdf).hexdigest(),
            }
        registry_path = folder / "registry.json"
        registry_path.write_text(json.dumps(registry, ensure_ascii=False), encoding="utf-8")

        prepared = []
        for identifier, case in cases.items():
            result = subprocess.run(
                [sys.executable, "-X", "utf8", "-m", "policy_analysis.retrieve",
                 str(registry_path), case["policy"], case["event"], case["facts"]],
                cwd=integration, capture_output=True, encoding="utf-8",
            )
            if result.returncode:
                raise ValueError(f"{identifier}: {result.stderr.strip()}")
            agent_input = json.loads(result.stdout)
            prepared.append({"id": identifier, "input": agent_input})
    return {
        "review_version": review["version"],
        "integration_commit": integration_commit,
        "sources": recorded_sources,
        "ready": sum(item["input"]["status"] == "ready" for item in prepared),
        "cases": prepared,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=Path, default=Path("examples/k5/review-cases.json"))
    parser.add_argument("--integration-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        repository = Path(__file__).resolve().parent
        review = json.loads(args.cases.read_bytes())
        report = prepare(review, repository, args.integration_dir.resolve(strict=True))
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                               encoding="utf-8")
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        parser.exit(2, f"K5 input preparation: {error}\n")
    print(f"Prepared {report['ready']} of {len(report['cases'])} cases for K3.")


if __name__ == "__main__":
    main()
