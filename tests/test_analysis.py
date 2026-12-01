from policy_analysis import analyze, simulate


def page(text):
    return {"id": "demo-policy", "source_file": "demo-policy.pdf", "pages": [{"page": 1, "text": text}]}


HAIL = "2.1. Покрывается ущерб от града. Лимит выплаты 100 000 руб. Франшиза 15 000 руб."
WEAR = "3.1. Естественный износ не покрывается."


def test_simulate_accepts_extracted_clauses_without_pdf():
    clause = {"kind": "coverage", "quote": HAIL[5:], "limit_rub": 100000,
              "deductible_rub": 15000, "source": {"page": 1, "clause_number": "2.1"}}
    result = simulate("hail", [clause])
    assert result["status"] == "decided"
    assert result["verdict"]["outcome"] == "payout"
    assert result["verdict"]["quote"] == clause["quote"]
    assert result["verdict"]["source"] == clause["source"]


def test_simulate_no_clauses():
    result = simulate("theft", [])
    assert result["status"] == "insufficient_evidence"
    assert result["verdict"] is None and result["message"]


def test_hail_and_sources():
    policy = page(HAIL + "\n" + WEAR)
    result = analyze(policy, "hail")
    assert result["status"] == "decided"
    verdict = result["verdict"]
    assert (verdict["outcome"], verdict["limit_rub"], verdict["deductible_rub"]) == ("payout", 100000, 15000)
    assert verdict["source"] == {"page": 1, "clause_number": "2.1"}
    for clause in result["clauses"]:
        assert clause["quote"] in policy["pages"][0]["text"]
        assert clause["explanation"]


def test_exclusion_takes_priority():
    result = analyze(page(HAIL + "\n4.2. Ущерб от града не покрывается."), "hail")
    assert result["verdict"]["outcome"] == "denied"
    assert result["verdict"]["source"]["clause_number"] == "4.2"


def test_wear_and_missing_evidence():
    policy = page(HAIL + "\n" + WEAR)
    verdict = analyze(policy, "wear")["verdict"]
    assert verdict["outcome"] == "denied"
    assert verdict["limit_rub"] is None and verdict["deductible_rub"] is None
    result = analyze(policy, "theft")
    assert result["status"] == "insufficient_evidence"
    assert result["verdict"] is None and result["message"]


def test_unnumbered_second_page():
    policy = {"id": "x", "source_file": "x.pdf", "pages": [{"page": 1, "text": ""}, {"page": 2, "text": "Естественный износ не покрывается."}]}
    verdict = analyze(policy, "wear")["verdict"]
    assert verdict["source"] == {"page": 2, "clause_number": None}
