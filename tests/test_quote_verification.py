from quote_verification import verify_quote


POLICY = {"document_id": "doc-1", "pages": [{"page_number": 1, "text": "Первый пункт."}, {"page_number": 2, "text": "Ущерб от града покрывается."}]}
SOURCE = {"document_id": "doc-1", "page_number": 2}


def test_quote_must_be_exact_on_the_correct_page_and_document():
    assert verify_quote(POLICY, "Ущерб от града покрывается.", SOURCE)
    assert not verify_quote(POLICY, "ущерб от града покрывается.", SOURCE)
    assert not verify_quote(POLICY, "Первый пункт.", SOURCE)
    assert not verify_quote(POLICY, "Ущерб от града покрывается.", {**SOURCE, "document_id": "other"})


def test_rejects_missing_invalid_or_ambiguous_sources():
    for policy, quote, source in [
        (POLICY, "", SOURCE), (POLICY, " ", SOURCE), (POLICY, "Ущерб", {"page_number": 2}),
        (POLICY, "Ущерб", {**SOURCE, "page_number": True}),
        ({**POLICY, "pages": POLICY["pages"] + [POLICY["pages"][1]]}, "Ущерб", SOURCE),
        ({"document_id": "doc-1", "pages": None}, "Ущерб", SOURCE),
        (None, "Ущерб", SOURCE),
    ]:
        assert not verify_quote(policy, quote, source)
