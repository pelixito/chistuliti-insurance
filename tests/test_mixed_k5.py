import pytest
from policy_analysis.clause_references import extract_clause_fragments
from policy_analysis.models import Policy, PolicyPage
from policy_analysis.registry import RegisteredDocument
from policy_analysis.retrieval import _matching_clauses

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
