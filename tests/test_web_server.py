import base64
import json
from contextlib import contextmanager
from http.client import HTTPConnection
from pathlib import Path
from threading import Thread
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest
from gigachat.exceptions import AuthenticationError, RateLimitError

import web_server
from web_server import make_server


ROOT = Path(__file__).resolve().parents[1]
DEMO_REQUEST = {"event_id": "theft", "facts": "Автомобиль угнали. Оба комплекта ключей не переданы."}


@contextmanager
def web_client(model_factory):
    with make_server(0, model_factory=model_factory) as server:
        worker = Thread(target=server.serve_forever)
        worker.start()
        connection = HTTPConnection("127.0.0.1", server.server_port, timeout=5)

        def fetch(method, path, body=None, headers=None):
            connection.request(method, path, body, headers or {})
            response = connection.getresponse()
            return response.status, response.read()

        try:
            yield fetch
        finally:
            connection.close()
            server.shutdown()
            worker.join()


def submit(fetch, payload, headers=None):
    status, body = fetch("POST", "/api/analyze", json.dumps(payload),
                         {"Content-Type": "application/json", **(headers or {})})
    return status, json.loads(body)


def denying_model(clauses, selected):
    responses = [
        {"status": "decided", "outcome": "denied", "clause_index": selected, "reason": "Применимо исключение."},
        {"facts": [{"clause_index": index, "fact": "Проверено.", "status": "confirmed"}
                   for index in range(clauses)], "reason": "Проверено."},
    ]
    return Mock(invoke=Mock(side_effect=[SimpleNamespace(content=json.dumps(reply)) for reply in responses]))


def uploaded_policy(event_id):
    pdf = (ROOT / "examples" / "demo-policy.pdf").read_bytes()
    return {"event_id": event_id, "facts": "Причина повреждения — естественный износ.",
            "filename": "Мой полис.pdf", "pdf_base64": base64.b64encode(pdf).decode()}


def test_site_and_demo_verdict_with_real_pdf_citations():
    model = denying_model(2, 1)
    with web_client(lambda: model) as fetch:
        assert fetch("GET", "/")[0] == 200
        assert fetch("GET", "/workspace.html")[0] == 200
        assert fetch("GET", "/examples/pilot/kasko-rules-v1.pdf")[0] == 200
        status, result = submit(fetch, DEMO_REQUEST)
        assert fetch("GET", "/.env")[0] == 404

    assert status == 200
    verdict = result["verdict"]
    assert verdict["outcome"] == "denied"
    assert [citation["source"]["page"] for citation in verdict["citations"]] == [12, 1, 2]
    first_request = json.loads(model.invoke.call_args_list[0].args[0][-1].content)
    assert first_request["facts"] == DEMO_REQUEST["facts"]
    assert "Угон не покрывается" in first_request["clauses"][1]["quote"]


def test_uploaded_pdf_supplies_source_and_quote():
    model = denying_model(1, 0)
    with web_client(lambda: model) as fetch:
        status, result = submit(fetch, uploaded_policy("wear"))

    assert status == 200
    verdict = result["verdict"]
    assert verdict["outcome"] == "denied"
    assert "износ" in verdict["quote"].lower()
    assert verdict["source"]["source_file"] == "Мой полис.pdf"
    assert verdict["source"]["page"] == 1
    assert len(verdict["citations"]) == 1


def test_missing_conditions_skip_model():
    factory = Mock()
    with web_client(factory) as fetch:
        status, result = submit(fetch, uploaded_policy("theft"))

    assert status == 200
    assert result["status"] == "insufficient_evidence"
    assert result["verdict"] is None
    factory.assert_not_called()


@pytest.mark.parametrize("overrides", [{"event_id": []}, {"facts": " "},
                                       {"filename": "bad.pdf", "pdf_base64": "%%%"},
                                       {"filename": "bad.pdf", "pdf_base64": "YmFk"}])
def test_bad_input_skips_model(overrides):
    factory = Mock()
    with web_client(factory) as fetch:
        status, result = submit(fetch, {**DEMO_REQUEST, **overrides})

    assert status == 400
    assert result["verdict"] is None
    factory.assert_not_called()


def test_requests_from_another_origin_are_rejected():
    factory = Mock()
    with web_client(factory) as fetch:
        status, _ = submit(fetch, DEMO_REQUEST, {"Origin": "https://example.org"})

    assert status == 403
    factory.assert_not_called()


def test_model_error_returns_readable_message_without_service_details():
    model = Mock(invoke=Mock(side_effect=RuntimeError("service details")))
    with web_client(lambda: model) as fetch:
        status, result = submit(fetch, DEMO_REQUEST)

    assert status == 502
    assert result["status"] == "error"
    assert result["verdict"] is None
    assert "GigaChat" in result["message"]
    assert "service details" not in result["message"]
    assert model.invoke.call_count == 1


def model_replies(*replies):
    return Mock(invoke=Mock(side_effect=[
        reply if isinstance(reply, Exception) else SimpleNamespace(content=json.dumps(reply))
        for reply in replies
    ]))


def hail_policy():
    payload = uploaded_policy("hail")
    payload.pop("event_id")
    return {**payload, "facts": "Машину побило градом."}


@pytest.mark.parametrize("missing_status", ["insufficient_evidence", "insufficient evidence"])
def test_chat_detects_event_and_continues_after_answer(missing_status):
    question = "Ущерб по предварительной оценке выше франшизы?"
    model = model_replies(
        {"event_id": "hail"},
        {"status": missing_status, "outcome": None, "clause_index": 0,
         "reason": "Размер ущерба неизвестен.", "question": question},
        {"status": "decided", "outcome": "payout", "clause_index": 0, "reason": "Условие выполнено."},
        {"facts": [{"clause_index": 0, "fact": "Ущерб выше франшизы.", "status": "confirmed"}],
         "reason": "Проверено."},
    )
    with web_client(lambda: model) as fetch:
        status, first = submit(fetch, hail_policy())
        assert status == 200
        assert first["status"] == "insufficient_evidence"
        assert first["event_id"] == "hail" and first["verdict"] is None
        assert first["question"] == question
        status, result = submit(fetch, {**hail_policy(), "event_id": first["event_id"],
                                       "clarifications": [{"question": question, "answer": "40 000 рублей"}]})
    assert status == 200
    assert result["verdict"]["outcome"] == "payout"
    source = result["verdict"]["citations"][0]["source"]
    assert (source["page"], source["clause_number"]) == (1, "2.1")
    calls = model.invoke.call_args_list
    assert len(calls) == 4
    for call in calls[2:]:
        facts = json.loads(call.args[0][-1].content)["facts"]
        assert "Машину побило градом" in facts and "40 000 рублей" in facts and question in facts
    instructions, input_message = calls[3].args[0]
    assert json.loads(input_message.content)["required_clause_indices"] == [0]
    example_line = next(line for line in instructions.content.splitlines() if line.startswith('{"facts":'))
    example = json.loads(example_line)
    assert {"clause_index", "fact", "status"} <= example["facts"][0].keys()
    assert isinstance(example["reason"], str)


def test_ambiguous_event_asks_before_using_pdf_clauses():
    model = model_replies({"event_id": "unclear"}, {"event_id": "unsupported"})
    with web_client(lambda: model) as fetch:
        initial = {**hail_policy(), "facts": "Что-то случилось с машиной."}
        status, result = submit(fetch, initial)
        assert status == 200
        assert result["status"] == "insufficient_evidence" and result["verdict"] is None
        assert result["question"].endswith("?")
        assert model.invoke.call_count == 1
        status, result = submit(fetch, {**initial, "clarifications": [
            {"question": result["question"], "answer": "Пожар в гараже."},
        ]})
    assert status == 200 and result["verdict"] is None and "question" not in result
    assert "пока недоступна" in result["message"]
    facts = model.invoke.call_args.args[0][-1].content
    assert "Что-то случилось с машиной" in facts and "Пожар в гараже" in facts


def test_unknown_fact_in_second_step_yields_question_without_payout():
    question = "Есть ли предварительная оценка ущерба?"
    model = model_replies(
        {"status": "decided", "outcome": "payout", "clause_index": 0, "reason": "Град покрывается."},
        {"facts": [{"clause_index": 0, "fact": "Размер ущерба неизвестен.", "status": "unknown",
                    "question": question}], "reason": "Уточнить размер ущерба."},
    )
    with web_client(lambda: model) as fetch:
        status, result = submit(fetch, {**hail_policy(), "event_id": "hail"})
    assert status == 200 and result["verdict"] is None
    assert result["question"] == question


def test_only_failed_model_step_is_retried(monkeypatch):
    pause = Mock()
    monkeypatch.setattr(web_server, "sleep", pause)
    model = model_replies(
        {"status": "decided", "outcome": "denied", "clause_index": 1, "reason": "Применимо исключение."},
        httpx.ReadTimeout("temporary error"),
        {"facts": [{"clause_index": i, "fact": "Проверено.", "status": "confirmed"} for i in range(2)],
         "reason": "Проверено."},
    )
    with web_client(lambda: model) as fetch:
        status, result = submit(fetch, DEMO_REQUEST)
    assert status == 200 and result["verdict"]["outcome"] == "denied"
    calls = model.invoke.call_args_list
    assert len(calls) == 3 and calls[1] == calls[2] and calls[0] != calls[1]
    pause.assert_called_once_with(1)


def test_exhausted_transient_error_offers_manual_retry(monkeypatch):
    pause = Mock()
    monkeypatch.setattr(web_server, "sleep", pause)
    model = model_replies(*(httpx.ConnectError("private error") for _ in range(3)))
    with web_client(lambda: model) as fetch:
        status, result = submit(fetch, hail_policy())
    assert status == 502 and result["retryable"] is True
    assert result["verdict"] is None and "private error" not in result["message"]
    assert model.invoke.call_count == 3
    assert [call.args[0] for call in pause.call_args_list] == [1, 2]


def test_authentication_error_is_not_retried(monkeypatch):
    pause = Mock()
    monkeypatch.setattr(web_server, "sleep", pause)
    model = model_replies(AuthenticationError("https://example.test/", 401, b"private", None))
    status = web_server.analyze(hail_policy(), lambda: model)
    assert status["status"] == "error" and "retryable" not in status
    assert model.invoke.call_count == 1
    pause.assert_not_called()


def test_rate_limit_respects_retry_after_and_stops_at_deadline(monkeypatch):
    pause = Mock()
    monkeypatch.setattr(web_server, "sleep", pause)
    model = model_replies(
        RateLimitError("https://example.test/", 429, None, httpx.Headers({"Retry-After": "3"})),
        RateLimitError("https://example.test/", 429, None, httpx.Headers({"Retry-After": "60"})),
    )
    result = web_server.analyze(hail_policy(), lambda: model)
    assert result["status"] == "error" and result["retryable"] is True
    assert model.invoke.call_count == 2
    pause.assert_called_once_with(3)
