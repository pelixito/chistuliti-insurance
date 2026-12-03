from policy_analysis.agent.quote_verification import verify_quote
from pathlib import Path
from pypdf import PdfReader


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


def test_quote_against_extracted_pdf_page():
    pdf = Path(__file__).resolve().parents[1] / "examples" / "demo-policy.pdf"
    reader = PdfReader(str(pdf))
    pages = [{"page_number": number, "text": page.extract_text()} for number, page in enumerate(reader.pages, 1)]
    policy = {"document_id": "demo", "pages": pages}
    quote = "Покрывается ущерб от града."
    assert verify_quote(policy, quote, {"document_id": "demo", "page_number": 1})
    assert not verify_quote(policy, quote + " Не существующее продолжение.", {"document_id": "demo", "page_number": 1})
