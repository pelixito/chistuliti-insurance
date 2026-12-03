import json
import sys
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

import pytest

import agent_cli
from policy_analysis.citations import attach_citations
from policy_analysis.retrieval import prepare_agent_input

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "agent-hail.json"
EXPLANATIONS = (
    {"explanation": "Полис покрывает ущерб от града."},
    {"explanation": "Износ не покрывается."},
)
DECISION = {"status": "decided", "outcome": "payout", "clause_index": 0, "reason": "Ущерб от града покрывается."}


class Model:
    def __init__(self, *responses):
        self.responses = iter(responses)
        self.calls = 0

    def invoke(self, messages):
        self.calls += 1
        response = next(self.responses)
        if isinstance(response, Exception):
            raise response
        return SimpleNamespace(content=json.dumps(response, ensure_ascii=False))


def fact_check(status, *, includes_exclusion=True):
    facts = [{"clause_index": 0, "fact": "Сумма ущерба выше франшизы.", "status": status}]
    if includes_exclusion:
        facts.append({"clause_index": 1, "fact": "Причина повреждения — град.", "status": "refuted"})
    return {"facts": facts, "reason": "Проверка суммы ущерба."}


def test_model_and_api_url_can_be_selected_per_run(monkeypatch):
    monkeypatch.setenv("GIGACHAT_CREDENTIALS", "test-key")
    monkeypatch.setenv("GIGACHAT_MODEL", "GigaChat-3-Ultra")
    monkeypatch.delenv("GIGACHAT_BASE_URL", raising=False)

    ultra = agent_cli.create_model(timeout=12, max_retries=0)

    assert ultra.model == "GigaChat-3-Ultra"
    assert ultra.base_url == "https://api.giga.chat/v1"
    assert ultra.timeout == 12
    assert ultra.max_retries == 0

    monkeypatch.setenv("GIGACHAT_MODEL", "GigaChat-2-Pro")
    monkeypatch.setenv("GIGACHAT_BASE_URL", "https://gigachat.devices.sberbank.ru/api/v1")
    pro = agent_cli.create_model()

    assert pro.model == "GigaChat-2-Pro"
    assert pro.base_url == "https://gigachat.devices.sberbank.ru/api/v1"


@pytest.mark.parametrize("model_id", [None, ""])
def test_default_model_is_pro(monkeypatch, model_id):
    monkeypatch.setenv("GIGACHAT_CREDENTIALS", "test-key")
    if model_id is None:
        monkeypatch.delenv("GIGACHAT_MODEL", raising=False)
    else:
        monkeypatch.setenv("GIGACHAT_MODEL", model_id)

    assert agent_cli.create_model().model == "GigaChat-2-Pro"


def test_agent_cli_accepts_conditions_from_pdf_registry(monkeypatch, capsys, tmp_path):
    registry = EXAMPLE.parent / "pilot" / "registry.json"
    incoming = prepare_agent_input(registry, "kasko-policy", "theft", "Машину угнали. Ключи не переданы.")
    path = tmp_path / "agent-input.json"
    path.write_text(json.dumps(incoming, ensure_ascii=False), encoding="utf-8")
    model = Model(
        {"status": "decided", "outcome": "denied", "clause_index": 1, "reason": "Ключи не переданы."},
        {"facts": [
            {"clause_index": 0, "fact": "Полис включает угон.", "status": "confirmed"},
            {"clause_index": 1, "fact": "Сработало исключение по ключам.", "status": "confirmed"},
        ], "reason": "Проверены покрытие и исключение."},
    )
    monkeypatch.setenv("GIGACHAT_CREDENTIALS", "test-key")
    monkeypatch.setattr(agent_cli, "load_dotenv", lambda: None)
    monkeypatch.setattr(agent_cli, "GigaChat", lambda **kwargs: model)
    monkeypatch.setattr(sys, "argv", ["agent_cli", str(path)])

    assert agent_cli.main() == 0

    result = attach_citations(incoming, json.loads(capsys.readouterr().out))
    assert result["verdict"]["outcome"] == "denied"
    assert [citation["source"]["page"] for citation in result["verdict"]["citations"]] == [12, 1, 2]


@pytest.mark.parametrize("quote_valid", [True, False])
def test_pdf_cli_checks_evidence_before_returning_verdict(monkeypatch, capsys, quote_valid):
    pdf = EXAMPLE.with_name("demo-policy.pdf")
    model = Model(DECISION, fact_check("confirmed", includes_exclusion=False))
    monkeypatch.setenv("GIGACHAT_CREDENTIALS", "test-key")
    monkeypatch.setattr(agent_cli, "load_dotenv", lambda: None)
    monkeypatch.setattr(agent_cli, "GigaChat", lambda **kwargs: model)
    if not quote_valid:
        monkeypatch.setattr(agent_cli, "verify_quote", lambda *args: False)
    monkeypatch.setattr(sys, "argv", ["agent_cli", "--pdf", str(pdf), "hail", "Град. Ущерб выше франшизы."])

    assert agent_cli.main() == (0 if quote_valid else 1)

    output = capsys.readouterr()
    result = json.loads(output.out)
    assert output.err == ""
    assert model.calls == 2
    if quote_valid:
        assert result["status"] == "decided"
        assert result["verdict"]["outcome"] == "payout"
        assert result["verdict"]["source"] == {
            "page": 1,
            "clause_number": "2.1",
            "document_id": sha256(pdf.read_bytes()).hexdigest(),
            "source_file": pdf.name,
        }
    else:
        assert result["status"] == "error"
        assert result["verdict"] is None
        assert "Цитата не найдена" in result["message"]


def test_pdf_without_recognized_conditions_for_event_skips_model():
    model = Model()
    result = agent_cli.run_pdf(EXAMPLE.with_name("demo-policy.pdf"), "theft", "Автомобиль угнан.", model)

    assert result["status"] == "insufficient_evidence"
    assert result["verdict"] is None
    assert "не найдено распознаваемых условий" in result["message"]
    assert model.calls == 0


@pytest.mark.parametrize("number", [None, "2.1"])
def test_parsed_pdf_cli_keeps_page_for_unnumbered_text(monkeypatch, capsys, tmp_path, number):
    quote = "Покрывается ущерб от града. Лимит выплаты — 100 000 ₽."
    document_id = "a" * 64
    source = {"document_id": document_id, "page_number": 2, "clause_number": number}
    policy = {
        "document_id": document_id,
        "source": "demo.pdf",
        "pages": [{"page_number": 1, "text": ""}, {"page_number": 2, "text": quote}],
        "clause_fragments": [{"text": quote, "source": source}] if number else [],
    }
    path = tmp_path / "policy.json"
    path.write_text(json.dumps(policy), encoding="utf-8")
    model = Model(DECISION, fact_check("confirmed", includes_exclusion=False))
    monkeypatch.setenv("GIGACHAT_CREDENTIALS", "test-key")
    monkeypatch.setattr(agent_cli, "load_dotenv", lambda: None)
    monkeypatch.setattr(agent_cli, "GigaChat", lambda **kwargs: model)
    monkeypatch.setattr(sys, "argv", ["agent_cli", "--parsed-pdf", str(path), "hail", "Автомобиль повреждён градом."])

    assert agent_cli.main() == 0

    verdict = json.loads(capsys.readouterr().out)["verdict"]
    assert verdict["quote"] == quote
    assert verdict["limit_rub"] == 100000
    assert verdict["source"] == {"document_id": document_id, "source_file": "demo.pdf", "page": 2, "clause_number": number}


def test_combined_cli_uses_existing_json_and_copies_sources(monkeypatch, capsys):
    model = Model(*EXPLANATIONS, DECISION, fact_check("confirmed"))
    monkeypatch.setenv("GIGACHAT_CREDENTIALS", "test-key")
    monkeypatch.setattr(agent_cli, "load_dotenv", lambda: None)
    monkeypatch.setattr(agent_cli, "GigaChat", lambda **kwargs: model)
    monkeypatch.setattr(sys, "argv", ["agent_cli", "--explain", str(EXAMPLE)])

    assert agent_cli.main() == 0

    output = capsys.readouterr()
    report = json.loads(output.out)
    data = json.loads(EXAMPLE.read_text(encoding="utf-8"))
    assert output.err == ""
    assert report["status"] == "ok" and report["event_id"] == data["event_id"]
    assert "Сверка с PDF не проводилась." in report["source_note"]
    items = report["explanations"]["items"]
    assert [item["explanation"] for item in items] == [answer["explanation"] for answer in EXPLANATIONS]
    assert [(item["quote"], item["source"]) for item in items] == [
        (clause["quote"], clause["source"]) for clause in data["clauses"]
    ]
    assert report["verdict_result"]["status"] == "decided"
    verdict = report["verdict_result"]["verdict"]
    assert verdict["outcome"] == "payout"
    assert verdict["reason"] == DECISION["reason"]
    for field in ("quote", "source", "limit_rub", "deductible_rub"):
        assert verdict[field] == data["clauses"][0][field]
    assert model.calls == 4


@pytest.mark.parametrize(
    "fail_explanation,fail_verdict,expected_items",
    [
        (False, True, ["ok", "ok"]),
        (True, False, ["error", "ok"]),
        (True, True, ["error", "ok"]),
    ],
)
def test_combined_demo_keeps_usable_results(fail_explanation, fail_verdict, expected_items):
    data = json.loads(EXAMPLE.read_text(encoding="utf-8"))
    error = RuntimeError("PRIVATE_SECRET")
    model = Model(
        error if fail_explanation else EXPLANATIONS[0],
        EXPLANATIONS[1],
        DECISION,
        error if fail_verdict else fact_check("confirmed"),
    )
    report = agent_cli.run_demo(data, model)

    assert report["status"] == "partial_error"
    assert [item["status"] for item in report["explanations"]["items"]] == expected_items
    assert report["verdict_result"]["status"] == ("error" if fail_verdict else "decided")
    assert "PRIVATE_SECRET" not in json.dumps(report)
    assert model.calls == 4


@pytest.mark.parametrize("with_explanation", [False, True])
def test_combined_cli_prints_errors_and_returns_one(monkeypatch, capsys, with_explanation):
    error = RuntimeError("PRIVATE_SECRET")
    model = Model(EXPLANATIONS[0] if with_explanation else error, error, error)
    monkeypatch.setenv("GIGACHAT_CREDENTIALS", "test-key")
    monkeypatch.setattr(agent_cli, "load_dotenv", lambda: None)
    monkeypatch.setattr(agent_cli, "GigaChat", lambda **kwargs: model)
    monkeypatch.setattr(sys, "argv", ["agent_cli", "--explain", str(EXAMPLE)])

    assert agent_cli.main() == 1

    output = capsys.readouterr()
    report = json.loads(output.out)
    assert report["status"] == ("partial_error" if with_explanation else "error")
    assert report["verdict_result"]["verdict"] is None
    assert report["verdict_result"]["message"]
    assert report["explanations"]["items"][1]["message"]
    if with_explanation:
        assert report["explanations"]["items"][0]["explanation"] == EXPLANATIONS[0]["explanation"]
    else:
        assert report["explanations"]["items"][0]["message"]
    assert "PRIVATE_SECRET" not in output.out + output.err
    assert model.calls == 3


def test_combined_demo_treats_missing_evidence_as_a_result():
    data = json.loads(EXAMPLE.read_text(encoding="utf-8"))
    model = Model(*EXPLANATIONS, DECISION, fact_check("unknown"))

    report = agent_cli.run_demo(data, model)

    assert report["status"] == "ok"
    assert report["explanations"]["status"] == "ok"
    assert report["verdict_result"]["status"] == "insufficient_evidence"
    assert report["verdict_result"]["verdict"] is None
    assert "Сумма ущерба выше франшизы." in report["verdict_result"]["message"]


@pytest.mark.parametrize("invalid", [{"event_id": " "}, {"facts": None}, {"clauses": []}])
def test_invalid_demo_input_never_reaches_model(invalid):
    data = json.loads(EXAMPLE.read_text(encoding="utf-8"))
    model = Model()

    with pytest.raises(ValueError):
        agent_cli.run_demo({**data, **invalid}, model)

    assert model.calls == 0


@pytest.mark.parametrize("field,value", [("source", {}), ("limit_rub", True), ("deductible_rub", -1)])
def test_invalid_second_clause_never_reaches_model(field, value):
    data = json.loads(EXAMPLE.read_text(encoding="utf-8"))
    data["clauses"][1][field] = value
    model = Model()

    with pytest.raises(ValueError):
        agent_cli.run_demo(data, model)

    assert model.calls == 0
