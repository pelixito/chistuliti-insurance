"""Check the evidence retrieved for RGS-02 from the pinned PDF.

Set K5_K2_DIR to the checkout containing the K2 retrieval module.
"""

from io import BytesIO
import json
import os
from pathlib import Path

import pytest
from pypdf import PdfReader

from prepare_k5_cases import git_output, prepare


ROOT = Path(__file__).resolve().parents[1]


def test_rgs_02_passes_the_theft_definition_to_the_agent():
    checkout = os.getenv("K5_K2_DIR")
    if not checkout:
        pytest.skip("Set K5_K2_DIR to the K2 checkout")
    directory = Path(checkout).resolve()
    assert (directory / "policy_analysis" / "retrieve.py").is_file()

    review = json.loads((ROOT / "examples/k5/review-cases.json").read_bytes())
    case = next(row for row in review["cases"] if row["id"] == "RGS-02")
    policy_id = case["policy"]
    source = review["sources"][policy_id]
    pdf = git_output(ROOT, "show", f"{source['commit']}:{source['path']}")
    definition = "Хищением признаётся утрата вследствие кражи, грабежа, разбоя или угона."
    assert definition in " ".join(PdfReader(BytesIO(pdf)).pages[0].extract_text().split())

    single_case = {**review, "sources": {policy_id: source}, "cases": [case]}
    prepared = prepare(single_case, ROOT, directory)["cases"][0]["input"]
    assert prepared["status"] == "ready"
    evidence = [
        item for clause in prepared["clauses"]
        for item in (clause, *clause["supporting_quotes"])
    ]
    assert any(
        item["source"]["registry_id"] == policy_id
        and item["source"]["page"] == 1
        and item["source"]["clause_number"] == "2"
        and definition in " ".join(item["quote"].split())
        for item in evidence
    ), "К2 не передал фразу об угоне из пункта 2 страницы 1"
