"""Evaluate one fixed gold dataset against saved analysis runs."""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re


def ratio(numerator, denominator):
    return numerator / denominator if denominator else None


def threshold(value, minimum, unavailable_reason):
    if value is None:
        return {"status": "unchecked", "reason": unavailable_reason}
    return {"status": "passed" if value >= minimum else "failed"}


def quote_status(documents, citation, normalize):
    pages = documents.get(citation["document"])
    if pages is None:
        return "missing_document"
    page = citation["page"]
    if type(page) is not int or not 1 <= page <= len(pages):
        return "invalid_page"
    if not pages[page - 1].strip():
        return "page_without_text"
    quote = normalize(citation["quote"])
    if not quote.strip() or quote not in normalize(pages[page - 1]):
        return "quote_mismatch"
    return "matched"


def index_cases(cases):
    indexed = {}
    for case in cases:
        identifier = case["id"]
        if not isinstance(identifier, str) or not identifier or identifier in indexed:
            raise ValueError(f"invalid or duplicate case id: {identifier!r}")
        indexed[identifier] = case
    return indexed


def check_gold(gold, documents, source_hashes, *, acceptance=True):
    issues = []
    try:
        cases = index_cases(gold["cases"])
    except (KeyError, TypeError, ValueError) as error:
        return {
            "status": "failed", "case_count": None, "distinct_readable_pdfs": None,
            "issues": [f"invalid cases: {error}"],
        }
    if not isinstance(gold.get("version"), str) or not gold["version"].strip():
        issues.append("missing gold version")
    if not cases or (acceptance and len(cases) != 25):
        issues.append(f"expected {'25' if acceptance else 'at least one'} cases, got {len(cases)}")
    for identifier, case in cases.items():
        for field in ("document", "decision", "exclusions", "gaps"):
            if field not in case:
                issues.append(f"{identifier}: missing {field}")
        if "decision" in case and case["decision"] not in ("выплата", "отказ", None):
            issues.append(f"{identifier}: invalid decision")
        for field in ("exclusions", "gaps"):
            values = case.get(field)
            if field in case and (
                not isinstance(values, list)
                or any(not isinstance(value, str) or not value.strip() for value in values)
                or len(set(values)) != len(values)
            ):
                issues.append(f"{identifier}: {field} must contain unique non-empty identifiers")
    referenced = {case["document"] for case in cases.values()
                  if isinstance(case.get("document"), str) and case["document"].strip()}
    for identifier, case in cases.items():
        if "document" in case and (
            not isinstance(case["document"], str) or not case["document"].strip()
        ):
            issues.append(f"{identifier}: invalid document identifier")
    readable = {
        identifier for identifier in referenced
        if any(page.strip() for page in documents.get(identifier, []))
    }
    for identifier in sorted(referenced - readable):
        issues.append(f"{identifier}: PDF unavailable or has no extractable text")
    distinct_pdfs = len({source_hashes[identifier] for identifier in readable})
    if acceptance and distinct_pdfs < 5:
        issues.append(f"expected at least five distinct readable PDFs, got {distinct_pdfs}")
    return {
        "status": "failed" if issues else "passed",
        "case_count": len(cases),
        "distinct_readable_pdfs": distinct_pdfs,
        "issues": issues,
    }


def response_citations(response):
    entries = [*response["clauses"]]
    if response["verdict"] is not None:
        entries.append(response["verdict"])
    return [
        {"document": entry["source"]["document_id"],
         "page": entry["source"]["page_number"],
         "clause": entry["source"]["clause_number"],
         "quote": entry["quote"]}
        for entry in entries
    ]


def evaluate(gold, run, validator, documents, normalize, *, acceptance=True):
    expected_cases = index_cases(gold["cases"])
    actual_cases = index_cases(run["cases"])
    unknown = actual_cases.keys() - expected_cases.keys()
    if unknown:
        raise ValueError(f"unknown run case ids: {sorted(unknown)}")
    if run["gold_version"] != gold["version"]:
        raise ValueError("the run used a different gold version")
    if not expected_cases:
        raise ValueError("gold must contain cases")
    if acceptance and (len(expected_cases) != 25 or
                       len({case["document"] for case in expected_cases.values()}) < 5):
        raise ValueError("acceptance requires 25 cases and at least five documents")

    details = []
    tp = fp = fn = matches = eligible = found = scored_gaps = unscored_exclusions = 0
    for identifier, expected in expected_cases.items():
        actual = actual_cases.get(identifier, {})
        response = actual.get("response")
        errors = []
        if "response" in actual:
            errors = [
                {"path": list(error.absolute_path), "message": error.message}
                for error in validator.iter_errors(response)
            ]
        verdict_error = None
        if actual.get("error"):
            verdict_error = "run_error"
        elif "response" not in actual:
            verdict_error = "missing_response"
        elif errors:
            verdict_error = "invalid_response"
        usable = verdict_error is None
        verdict = response["verdict"] if usable else None
        decision = verdict["outcome"] if verdict is not None else None
        matched = usable and decision == expected["decision"]
        if usable and not matched:
            verdict_error = "different_verdict"
        matches += matched

        annotation_errors = {}
        if usable:
            for field in ("exclusions", "gaps"):
                values = actual.get(field)
                if not isinstance(values, list) or any(
                    not isinstance(value, str) or not value.strip() for value in values
                ):
                    annotation_errors[field] = "expected a list of non-empty identifiers"

        wanted = Counter(expected["exclusions"])
        exclusions_annotated = "exclusions" not in annotation_errors
        predicted = Counter(actual["exclusions"] if usable and exclusions_annotated else [])
        correct = wanted & predicted
        extra = predicted - wanted
        missed = wanted - predicted if exclusions_annotated else Counter()
        unscored_exclusions += not exclusions_annotated
        tp += correct.total()
        fp += extra.total()
        fn += missed.total()
        gaps = set(expected["gaps"])
        gaps_scored = usable and "gaps" not in annotation_errors
        seen = set(actual["gaps"] if gaps_scored else [])
        eligible += len(gaps)
        found += len(gaps & seen)
        if gaps_scored:
            scored_gaps += len(gaps)
        details.append({
            "id": identifier,
            "expected_decision": expected["decision"],
            "actual_decision": decision,
            "verdict_matched": matched,
            "run_error": actual.get("error") or (
                "missing_response" if "response" not in actual else None
            ),
            "verdict_error": verdict_error,
            "schema_errors": errors,
            "annotation_errors": annotation_errors,
            "quotes": [
                {**citation, "status": quote_status(documents, citation, normalize)}
                for citation in (
                    response_citations(response) + actual.get("citations", []) if usable else []
                )
            ],
            "tp": list(correct.elements()),
            "fp": list(extra.elements()),
            "fn": list(missed.elements()),
            "found_gaps": sorted(gaps & seen),
            "missed_gaps": sorted(gaps - seen) if gaps_scored else [],
            "unscored_gaps": [] if gaps_scored else sorted(gaps),
            "unexpected_gaps": sorted(seen - gaps),
        })

    precision = None if unscored_exclusions else ratio(tp, tp + fp)
    agreement = matches / len(expected_cases)
    return {
        "configuration": run.get("configuration"),
        "tp": tp, "fp": fp, "fn": fn,
        "precision": precision,
        "recall": None if unscored_exclusions else ratio(tp, tp + fn),
        "unscored_exclusion_cases": unscored_exclusions,
        "matched": matches, "mismatched": len(expected_cases) - matches,
        "agreement": agreement,
        "found_gaps": found, "gold_gaps": eligible,
        "unscored_gaps": eligible - scored_gaps,
        "gap_recall": ratio(found, eligible) if scored_gaps == eligible else None,
        "precision_target": threshold(
            precision if acceptance else None, 0.85,
            ("missing or invalid exclusion annotations" if unscored_exclusions
             else "no predicted exclusions") if acceptance else "pilot run",
        ),
        "agreement_target": threshold(
            agreement if acceptance else None, 0.80, "pilot run"
        ),
        "cases": details,
    }


def compare_modes(baseline, audited, formula, *, acceptance=True):
    before = baseline["gap_recall"]
    after = audited["gap_recall"]
    baseline_configuration = baseline.get("configuration")
    audited_configuration = audited.get("configuration")
    same_configuration = None
    if all(isinstance(config, dict) and config
           for config in (baseline_configuration, audited_configuration)):
        same_configuration = baseline_configuration == audited_configuration
    difference = None
    if same_configuration and before is not None and after is not None:
        difference = after - before
    relative = None if difference is None else ratio(difference, before)
    uplift = {"relative": relative, "percentage_points": difference}.get(formula)
    if same_configuration is None:
        reason = "baseline and audited configurations are required"
    elif not same_configuration:
        reason = "baseline and audited configurations differ"
    elif not acceptance:
        reason = "pilot run"
    elif formula is None:
        reason = "uplift formula has not been selected"
    elif baseline.get("unscored_gaps") or audited.get("unscored_gaps"):
        reason = "missing or invalid responses or gap annotations"
    elif difference is None:
        reason = "no annotated gaps"
    else:
        reason = "zero baseline makes relative uplift undefined"
    audited_cases = {case["id"]: case for case in audited.get("cases", [])}
    paired_gaps = []
    for case in baseline.get("cases", []):
        reviewed = audited_cases[case["id"]]
        before_found = set(case["found_gaps"])
        after_found = set(reviewed["found_gaps"])
        before_unscored = set(case["unscored_gaps"])
        after_unscored = set(reviewed["unscored_gaps"])
        for gap in sorted(before_found | set(case["missed_gaps"]) | before_unscored):
            paired_gaps.append({
                "case_id": case["id"],
                "gap": gap,
                "without_auditor": None if gap in before_unscored else gap in before_found,
                "with_auditor": None if gap in after_unscored else gap in after_found,
            })
    return {
        "baseline_gap_recall": before,
        "audited_gap_recall": after,
        "relative_uplift": relative,
        "percentage_points": None if difference is None else difference * 100,
        "formula": formula,
        "same_configuration": same_configuration,
        "paired_gaps": paired_gaps,
        "uplift_target": threshold(uplift if acceptance else None, 0.30 - 1e-12, reason),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("gold", "sources", "report"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--schema", type=Path)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--audited", type=Path, help="saved run with the auditor enabled")
    parser.add_argument("--check-gold", action="store_true", help="check the dataset and PDFs only")
    parser.add_argument("--pilot", action="store_true")
    parser.add_argument("--quote-whitespace", choices=("exact", "collapse"), default="exact")
    parser.add_argument("--uplift-formula", choices=("relative", "percentage_points"))
    args = parser.parse_args()
    if args.check_gold and (args.schema or args.baseline or args.audited or args.uplift_formula):
        parser.error("--check-gold only needs --gold, --sources and --report")
    if not args.check_gold and (args.schema is None or args.baseline is None):
        parser.error("--schema and --baseline are required for an evaluation")

    try:
        from pypdf import PdfReader
        from pypdf.errors import PyPdfError

        inputs = {}
        fingerprints = {}
        for name in ("gold", "schema", "sources", "baseline", "audited"):
            path = getattr(args, name)
            if path is None:
                continue
            raw = path.read_bytes()
            inputs[name] = json.loads(raw)
            fingerprints[name] = hashlib.sha256(raw).hexdigest()

        documents = {}
        source_hashes = {}
        source_errors = {}
        for identifier, relative_path in inputs["sources"].items():
            path = args.sources.parent / relative_path
            try:
                with path.open("rb") as stream:
                    source_hashes[identifier] = hashlib.file_digest(stream, "sha256").hexdigest()
                    if (re.fullmatch(r"[a-f0-9]{64}", identifier)
                            and identifier != source_hashes[identifier]):
                        source_errors[identifier] = "PDF SHA-256 does not match document ID"
                        continue
                    stream.seek(0)
                    documents[identifier] = [page.extract_text() for page in PdfReader(stream).pages]
            except (OSError, PyPdfError) as error:
                source_errors[identifier] = str(error)

        normalize = str if args.quote_whitespace == "exact" else lambda text: " ".join(text.split())
        acceptance = not args.pilot
        gold = inputs["gold"]
        if args.check_gold or acceptance:
            gold_check = check_gold(gold, documents, source_hashes, acceptance=acceptance)
            if args.check_gold or gold_check["status"] == "failed":
                report = dict(gold_check) if args.check_gold else {
                    "evaluation": "acceptance", "gold_check": gold_check,
                }
                report["input_sha256"] = fingerprints
                report["source_errors"] = source_errors
                args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                                       encoding="utf-8")
                return 0 if gold_check["status"] == "passed" else 1

        from jsonschema.validators import validator_for

        schema = inputs["schema"]
        validator_class = validator_for(schema, default=None)
        if validator_class is None:
            raise ValueError("schema must specify a supported JSON Schema dialect")
        validator_class.check_schema(schema)
        validator = validator_class(schema)
        baseline = evaluate(gold, inputs["baseline"], validator, documents, normalize,
                            acceptance=acceptance)
        report = {
            "evaluation": "acceptance" if acceptance else "pilot",
            "gold_version": gold["version"],
            "input_sha256": fingerprints,
            "source_sha256": source_hashes,
            "source_errors": source_errors,
            "quote_whitespace": args.quote_whitespace,
            "without_auditor": baseline,
        }
        if args.audited is None:
            report["ablation"] = {"uplift_target": {
                "status": "unchecked", "reason": "audited run not provided",
            }}
        else:
            audited = evaluate(gold, inputs["audited"], validator, documents, normalize,
                               acceptance=acceptance)
            report["with_auditor"] = audited
            report["ablation"] = compare_modes(baseline, audited, args.uplift_formula,
                                               acceptance=acceptance)
        args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                               encoding="utf-8")
    except (OSError, ValueError, TypeError, KeyError, ImportError) as error:
        parser.exit(2, f"quality evaluation: {error}\n")


if __name__ == "__main__":
    raise SystemExit(main())
