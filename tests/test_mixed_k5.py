import json
from pathlib import Path

import pytest
from policy_analysis.clause_references import extract_clause_fragments
from policy_analysis.models import Policy, PolicyPage
from policy_analysis.pdf_ingestion import read_policy_pdf
from policy_analysis.registry import RegisteredDocument
from policy_analysis.retrieval import _matching_clauses, prepare_agent_input

@pytest.mark.parametrize("event,kind,quote", [
    ("wear", "exclusion", "Износ и самостоятельная поломка исключаются."),
    ("theft", "coverage", "Угон покрывается."),
])
def test_mixed_section_keeps_event_specific_label(event, kind, quote):
    doc_id = "a" * 64
    parts = ("2. Покрываются повреждения при ДТП. "
             "Угон покрывается. "
             "Износ и самостоятельная поломка исключаются.")
    pages = (PolicyPage(1, parts),)
    policy = Policy(doc_id, "sample.pdf", pages, extract_clause_fragments(pages, doc_id))
    entry = RegisteredDocument(source="sample.pdf", insurer="Test", insurance_type="kasko",
                               kind="policy", edition="test")
    assert [(row["kind"], row["quote"]) for row in _matching_clauses(
        policy, "sample", entry, event, ()
    )] == [(kind, quote)]


def test_rgs_02_quotes_theft_sentence_from_clause_two(tmp_path):
    pdf = Path(__file__).resolve().parents[1] / "kasko/filled/kasko-rosgosstrakh.pdf"
    registry = tmp_path / "registry.json"
    registry.write_text(json.dumps({"filled-rgs": {
        "source": str(pdf), "insurer": "Росгосстрах", "insurance_type": "kasko",
        "kind": "policy", "edition": "Учебный образец «Простые правила»",
    }}), encoding="utf-8")

    result = prepare_agent_input(registry, "filled-rgs", "theft", "Угон подтверждён.")

    assert result["status"] == "ready"
    coverage = [clause for clause in result["clauses"] if clause["kind"] == "coverage"]
    assert [" ".join(clause["quote"].split()) for clause in coverage] == [
        "Хищением признаётся утрата вследствие кражи, грабежа, разбоя или угона."
    ]
    clause = coverage[0]
    assert clause["source"]["page"] == 1
    assert clause["source"]["clause_number"] == "2"
    assert clause["quote"] in read_policy_pdf(pdf).pages[0].text
    assert any("Ущерб и хищение:" in evidence["quote"] for evidence in clause["supporting_quotes"])


def test_theft_definition_alone_does_not_create_coverage():
    doc_id = "a" * 64
    pages = (PolicyPage(1, "2. Ущерб, хищение и исключения\n"
        "Ущерб покрывается при ДТП. Хищением признаётся утрата вследствие угона. "
        "Износ исключён."),)
    policy = Policy(doc_id, "sample.pdf", pages, extract_clause_fragments(pages, doc_id))
    entry = RegisteredDocument(source="sample.pdf", insurer="Test", insurance_type="kasko",
                               kind="policy", edition="test")

    assert list(_matching_clauses(policy, "sample", entry, "theft", ())) == []
