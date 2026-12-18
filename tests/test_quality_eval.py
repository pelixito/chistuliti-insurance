import hashlib
import json
from copy import deepcopy
import subprocess
import sys
from pathlib import Path

import pytest
import jsonschema
import pypdf

from quality_eval import check_gold, compare_modes, evaluate, quote_status


SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "required": ["policy", "clauses", "verdict"],
    "properties": {
        "policy": {"type": "object"},
        "clauses": {"type": "array"},
        "verdict": {"anyOf": [
            {"type": "object", "required": ["outcome", "quote", "source"],
             "properties": {"outcome": {"enum": ["paid", "denied"]}}},
            {"type": "null"},
        ]},
    },
}
RESPONSE = {"policy": {}, "clauses": [], "verdict": {
    "outcome": "paid", "quote": "Hail is covered.",
    "source": {"document_id": "pdf", "page_number": 1, "clause_number": "1"},
}}


@pytest.mark.parametrize("citation, status", [
    ({"document": "pdf", "page": 2, "quote": "exact text"}, "matched"),
    ({"document": "pdf", "page": 1, "quote": "exact text"}, "quote_mismatch"),
    ({"document": "pdf", "page": 2, "quote": "Exact text"}, "quote_mismatch"),
    ({"document": "pdf", "page": 3, "quote": "exact text"}, "page_without_text"),
    ({"document": "pdf", "page": 0, "quote": "exact text"}, "invalid_page"),
    ({"document": "other", "page": 2, "quote": "exact text"}, "missing_document"),
])
def test_citations(citation, status):
    assert quote_status({"pdf": ["other", "exact text", ""]}, citation, str) == status


def test_metrics_on_exactly_25_cases():
    class ValidResponses:
        def iter_errors(self, response):
            return []

    gold = {"version": "test", "cases": [
        {"id": str(i), "document": str(i % 5), "decision": "paid",
         "exclusions": ["A", "B"], "gaps": []}
        for i in range(25)
    ]}
    run = {"gold_version": "test", "configuration": {}, "cases": [
        {"id": str(i), "response": RESPONSE,
         "exclusions": ["A", "A", "C"], "gaps": []}
        for i in range(20)
    ]}
    report = evaluate(gold, run, ValidResponses(), {}, str)
    assert (report["tp"], report["fp"], report["fn"]) == (20, 40, 30)
    assert report["precision"] == pytest.approx(1 / 3)
    assert report["recall"] == 0.4
    assert (report["matched"], report["mismatched"]) == (20, 5)
    assert report["agreement_target"]["status"] == "passed"
    assert report["precision_target"]["status"] == "failed"
    assert report["cases"][-1]["run_error"] == "missing_response"
    assert report["gap_recall"] is None


@pytest.mark.parametrize("annotations", [{}, {"exclusions": "A", "gaps": "G"}])
def test_missing_or_invalid_annotations_preserve_verdict_and_block_metrics(annotations):
    gold = {"version": "test", "cases": [
        {"id": "test", "decision": "paid", "exclusions": ["A"], "gaps": ["G"]},
    ]}
    run = {"gold_version": "test", "configuration": {"rules_version": "test"}, "cases": [
        {"id": "test", "response": RESPONSE, **annotations},
    ]}
    validator = jsonschema.Draft202012Validator(SCHEMA)
    report = evaluate(gold, run, validator, {}, str, acceptance=False)
    assert report["matched"] == 1
    assert report["precision"] is None
    assert report["recall"] is None
    assert report["gap_recall"] is None
    assert report["cases"][0]["unscored_gaps"] == ["G"]
    assert report["cases"][0]["annotation_errors"].keys() == {"exclusions", "gaps"}


def test_gold_check_requires_five_distinct_readable_pdfs_and_valid_annotations():
    cases = [
        {"id": str(i), "document": str(i % 5), "decision": "отказ",
         "exclusions": [], "gaps": []}
        for i in range(25)
    ]
    documents = {str(i): ["Text"] for i in range(5)}
    hashes = {str(i): f"hash-{i}" for i in range(5)}
    gold = {"version": "test", "cases": cases}
    assert check_gold(gold, documents, hashes)["status"] == "passed"
    hashes["4"] = hashes["3"]
    cases[0]["gaps"] = ["G", "G"]
    report = check_gold(gold, documents, hashes)
    assert report["status"] == "failed"
    assert report["distinct_readable_pdfs"] == 4
    assert report["issues"] == [
        "0: gaps must contain unique non-empty identifiers",
        "expected at least five distinct readable PDFs, got 4",
    ]
    cases[0]["id"] = cases[1]["id"]
    assert "duplicate case id" in check_gold(gold, documents, hashes)["issues"][0]


def test_cli_checks_gold_without_a_schema_or_run(tmp_path):
    gold = tmp_path / "gold.json"
    gold.write_text(json.dumps({"version": "test", "cases": [
        {"id": "test", "document": "missing", "decision": None,
         "exclusions": [], "gaps": []}
    ]}), encoding="utf-8")
    sources = tmp_path / "sources.json"
    sources.write_text('{"missing": "missing.pdf"}', encoding="utf-8")
    report_path = tmp_path / "report.json"
    script = Path(__file__).resolve().parents[1] / "quality_eval.py"
    output = subprocess.run([
        sys.executable, str(script), "--check-gold", "--pilot", "--gold", str(gold),
        "--sources", str(sources), "--report", str(report_path),
    ], capture_output=True)
    assert output.returncode == 1
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["issues"] == ["missing: PDF unavailable or has no extractable text"]
    assert "missing" in report["source_errors"]


def test_ablation_requires_formula_and_handles_zero_baseline():
    configuration = {"rules_version": "test"}
    baseline = {"gap_recall": 0, "configuration": configuration}
    audited = {"gap_recall": 0.30, "configuration": configuration}
    assert compare_modes(baseline, audited, None)["uplift_target"]["status"] == "unchecked"
    assert compare_modes(baseline, audited, "relative")["relative_uplift"] is None
    assert compare_modes(baseline, audited, "percentage_points")["uplift_target"]["status"] == "passed"
    result = compare_modes({**baseline, "gap_recall": 0.5},
                           {**audited, "gap_recall": 0.65}, "relative")
    assert result["relative_uplift"] == pytest.approx(0.30)
    assert result["uplift_target"]["status"] == "passed"


def test_missing_run_response_cannot_inflate_auditor_uplift():
    gold = {"version": "test", "cases": [
        {"id": "test", "decision": "paid", "exclusions": [], "gaps": ["G"]}
    ]}
    run = {"gold_version": "test", "configuration": {"rules_version": "test"}, "cases": []}
    validator = jsonschema.Draft202012Validator(SCHEMA)
    baseline = evaluate(gold, run, validator, {}, str, acceptance=False)
    audited = evaluate(gold, {**run, "cases": [
        {"id": "test", "response": RESPONSE, "exclusions": [], "gaps": ["G"]}
    ]}, validator, {}, str, acceptance=False)
    assert baseline["unscored_gaps"] == 1
    result = compare_modes(baseline, audited, "percentage_points")
    assert result["uplift_target"] == {
        "status": "unchecked",
        "reason": "missing or invalid responses or gap annotations",
    }
    assert result["paired_gaps"] == [{
        "case_id": "test", "gap": "G", "without_auditor": None, "with_auditor": True,
    }]


def test_different_run_configurations_prevent_uplift_scoring():
    baseline = {"gap_recall": 0.4, "configuration": {"rules_version": "v1"}}
    audited = {"gap_recall": 0.8, "configuration": {"rules_version": "v2"}}
    report = compare_modes(baseline, audited, "relative")
    assert report["same_configuration"] is False
    assert report["relative_uplift"] is None
    assert report["percentage_points"] is None
    assert report["uplift_target"] == {
        "status": "unchecked", "reason": "baseline and audited configurations differ",
    }


@pytest.mark.parametrize("configuration", [{}, None, "invalid"])
def test_missing_run_configuration_prevents_uplift_scoring(configuration):
    baseline = {"gap_recall": 0.4, "configuration": configuration}
    audited = {"gap_recall": 0.8, "configuration": configuration}
    report = compare_modes(baseline, audited, "relative")
    assert report["same_configuration"] is None
    assert report["relative_uplift"] is None
    assert report["uplift_target"] == {
        "status": "unchecked", "reason": "baseline and audited configurations are required",
    }


@pytest.mark.parametrize("response, valid", [
    (RESPONSE, True),
    ({"policy": {}, "clauses": []}, False),
    ({**RESPONSE, "clauses": {}}, False),
    ({**RESPONSE, "verdict": "unknown"}, False),
])
def test_response_validation_with_synthetic_schema(response, valid):
    gold = {"version": "test", "cases": [
        {"id": "test", "decision": "paid", "exclusions": [], "gaps": []}
    ]}
    run = {"gold_version": "test", "configuration": {}, "cases": [
        {"id": "test", "response": response,
         "exclusions": [], "gaps": []}
    ]}
    result = evaluate(gold, run, jsonschema.Draft202012Validator(SCHEMA), {}, str,
                      acceptance=False)
    assert bool(result["cases"][0]["schema_errors"]) is not valid
    assert result["cases"][0]["verdict_matched"] is valid
    assert result["precision"] is None


def test_team_contract_example():
    root = Path(__file__).resolve().parents[1]
    paths = ["schemas/policy-analysis.schema.json", "examples/policy-analysis.json"]
    if all((root / path).is_file() for path in paths):
        schema, example = [json.loads((root / path).read_bytes()) for path in paths]
    else:
        snapshots = [
            subprocess.run(
                ["git", "show", f"origin/feat/pdf-ingestion:{path}"],
                cwd=root, capture_output=True,
            )
            for path in paths
        ]
        if any(result.returncode for result in snapshots):
            pytest.skip("team contract files are unavailable")
        schema, example = [json.loads(result.stdout) for result in snapshots]

    validator_class = jsonschema.validators.validator_for(schema)
    validator_class.check_schema(schema)
    validator = validator_class(schema)
    validator.validate(example)
    validator.validate({**example, "verdict": None})
    assert not validator.is_valid({key: value for key, value in example.items()
                                   if key != "policy"})
    assert not validator.is_valid({**example, "clauses": {}})
    assert not validator.is_valid({
        **example, "verdict": {**example["verdict"], "outcome": "unknown"},
    })


def write_text_pdf(path, text):
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    writer = pypdf.PdfWriter()
    page = writer.add_blank_page(200, 200)
    name = NameObject
    font = DictionaryObject({
        name("/Type"): name("/Font"), name("/Subtype"): name("/Type1"),
        name("/BaseFont"): name("/Helvetica"),
    })
    page[name("/Resources")] = DictionaryObject({
        name("/Font"): DictionaryObject({name("/F1"): font})
    })
    content = DecodedStreamObject()
    content.set_data(f"BT /F1 12 Tf 10 20 Td ({text}) Tj ET".encode("ascii"))
    page[name("/Contents")] = content
    writer.write(path)


@pytest.mark.parametrize("wrong_pdf", [False, True])
def test_cli_with_pdf_and_report(tmp_path, wrong_pdf):
    pdf = tmp_path / "policy.pdf"
    write_text_pdf(pdf, "Hail is covered.")
    document_id = "0" * 64 if wrong_pdf else hashlib.sha256(pdf.read_bytes()).hexdigest()
    gold = {"version": "test", "cases": [
        {"id": "test", "decision": "paid", "exclusions": [], "gaps": ["G"]}
    ]}
    verdict = {**RESPONSE["verdict"], "source": {
        **RESPONSE["verdict"]["source"], "document_id": document_id,
    }}
    case = {"id": "test", "response": {**RESPONSE, "verdict": verdict}, "exclusions": []}
    baseline = {"gold_version": "test", "configuration": {}, "cases": [{**case, "gaps": []}]}
    audited = {**baseline, "cases": [{**case, "gaps": ["G"]}]}
    inputs = {"gold": gold, "schema": SCHEMA,
              "sources": {document_id: "policy.pdf", "missing": "missing.pdf"},
              "baseline": baseline, "audited": audited}
    report_path = tmp_path / "report.json"
    script = Path(__file__).resolve().parents[1] / "quality_eval.py"
    command = [sys.executable, str(script), "--pilot", "--report", str(report_path)]
    for label, data in inputs.items():
        path = tmp_path / f"{label}.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        command.extend([f"--{label}", str(path)])
    subprocess.run(command, check=True, capture_output=True)
    report = json.loads(report_path.read_text(encoding="utf-8"))
    quote = report["with_auditor"]["cases"][0]["quotes"][0]
    if wrong_pdf:
        assert quote["status"] == "missing_document"
        assert report["source_errors"][document_id] == "PDF SHA-256 does not match document ID"
    else:
        assert quote["status"] == "matched"
    assert report["ablation"]["audited_gap_recall"] == 1
    assert report["ablation"]["uplift_target"]["status"] == "unchecked"
    assert "missing" in report["source_errors"]
    assert set(report["input_sha256"]) == inputs.keys()


@pytest.mark.parametrize("with_pdfs", [True, False])
def test_cli_compares_25_verdicts_without_auditor(tmp_path, with_pdfs):
    gold = {"version": "test", "cases": [
        {"id": str(i), "document": str(i % 5), "decision": "выплата",
         "exclusions": [], "gaps": []}
        for i in range(25)
    ]}
    response = {**RESPONSE, "verdict": {**RESPONSE["verdict"], "outcome": "выплата"}}
    schema = deepcopy(SCHEMA)
    schema["properties"]["verdict"]["anyOf"][0]["properties"]["outcome"]["enum"] = ["выплата", "отказ"]
    baseline = {"gold_version": "test", "configuration": {}, "cases": [
        {"id": str(i), "response": response, "exclusions": [], "gaps": []}
        for i in range(20)
    ]}
    baseline["cases"].extend([
        {"id": "20", "error": "timeout"},
        {"id": "21", "response": {}},
        {"id": "22", "response": {**RESPONSE, "verdict": None}, "exclusions": [], "gaps": []},
    ])
    report_path = tmp_path / "report.json"
    script = Path(__file__).resolve().parents[1] / "quality_eval.py"
    command = [sys.executable, str(script), "--report", str(report_path)]
    sources = {str(i): f"policy-{i}.pdf" for i in range(5)}
    if with_pdfs:
        for i, filename in sources.items():
            write_text_pdf(tmp_path / filename, f"Sample policy {i}")
    for label, data in {"gold": gold, "schema": schema, "sources": sources,
                        "baseline": baseline}.items():
        path = tmp_path / f"{label}.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        command.extend([f"--{label}", str(path)])
    result = subprocess.run(command, capture_output=True)
    report = json.loads(report_path.read_text(encoding="utf-8"))
    if not with_pdfs:
        assert result.returncode == 1
        assert report["gold_check"]["status"] == "failed"
        assert len(report["source_errors"]) == 5
        assert "without_auditor" not in report
        return
    assert result.returncode == 0
    baseline_report = report["without_auditor"]
    assert baseline_report["matched"] == 20
    assert baseline_report["mismatched"] == 5
    assert baseline_report["agreement_target"]["status"] == "passed"
    assert [case["verdict_error"] for case in baseline_report["cases"][20:]] == [
        "run_error", "invalid_response", "different_verdict",
        "missing_response", "missing_response",
    ]
    assert report["ablation"]["uplift_target"]["status"] == "unchecked"
