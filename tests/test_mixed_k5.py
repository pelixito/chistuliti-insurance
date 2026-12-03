import json
import re
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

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


@pytest.mark.parametrize("separator", [" ", "\n"], ids=["inline", "line-break"])
def test_rgs_02_quotes_theft_sentence_from_clause_two(tmp_path, separator):
    pdf = Path(__file__).resolve().parents[1] / "kasko/filled/kasko-rosgosstrakh.pdf"
    document = read_policy_pdf(pdf)
    first_page, *other_pages = document.pages
    page_text, replacements = re.subn(
        r"(Покрытие\s+и\s+премия)\s+(?=Ущерб\s+и\s+хищение:)",
        lambda match: match[1] + separator,
        first_page.text,
    )
    assert replacements == 1
    pages = (replace(first_page, text=page_text), *other_pages)
    document = replace(
        document, pages=pages,
        clause_fragments=extract_clause_fragments(pages, document.document_id),
    )
    registry = tmp_path / "registry.json"
    registry.write_text(json.dumps({"filled-rgs": {
        "source": str(pdf), "insurer": "Росгосстрах", "insurance_type": "kasko",
        "kind": "policy", "edition": "Учебный образец «Простые правила»",
    }}), encoding="utf-8")

    with patch("policy_analysis.registry.read_policy_pdf", return_value=document):
        result = prepare_agent_input(registry, "filled-rgs", "theft", "Угон подтверждён.")

    assert result["status"] == "ready"
    coverage = [clause for clause in result["clauses"] if clause["kind"] == "coverage"]
    assert [" ".join(clause["quote"].split()) for clause in coverage] == [
        "Хищением признаётся утрата вследствие кражи, грабежа, разбоя или угона."
    ]
    clause = coverage[0]
    assert clause["source"]["page"] == 1
    assert clause["source"]["clause_number"] == "2"
    assert clause["quote"] in document.pages[0].text
    assert any(
        evidence["quote"].startswith(f"Покрытие и премия{separator}Ущерб и хищение:")
        and evidence["quote"] in page_text
        for evidence in clause["supporting_quotes"]
    )


def test_theft_definition_alone_does_not_create_coverage():
    doc_id = "a" * 64
    pages = (PolicyPage(1, "2. Ущерб, хищение и исключения\n"
        "Ущерб покрывается при ДТП. Хищением признаётся утрата вследствие угона. "
        "Износ исключён."),)
    policy = Policy(doc_id, "sample.pdf", pages, extract_clause_fragments(pages, doc_id))
    entry = RegisteredDocument(source="sample.pdf", insurer="Test", insurance_type="kasko",
                               kind="policy", edition="test")

    assert list(_matching_clauses(policy, "sample", entry, "theft", ())) == []
