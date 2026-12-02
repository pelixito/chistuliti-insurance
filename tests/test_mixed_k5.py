import pytest

from policy_analysis.clause_references import extract_clause_fragments
from policy_analysis.models import Policy, PolicyPage
from policy_analysis.retrieval import select_policy_clauses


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
    assert [(row["kind"], row["quote"]) for row in select_policy_clauses(policy, event)] == [(kind, quote)]
