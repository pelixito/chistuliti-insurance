import base64
import json
from contextlib import contextmanager
from http.client import HTTPConnection
from pathlib import Path
from threading import Thread
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from policy_analysis.web import make_server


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
        assert fetch("GET", "/assets/brand.svg")[0] == 200
        assert fetch("GET", "/assets/kasko-road-background.webp")[0] == 200
        status, pdf = fetch("GET", "/examples/pilot/kasko-rules-v1.pdf?version=1")
        assert status == 200
        assert pdf == (ROOT / "examples" / "pilot" / "kasko-rules-v1.pdf").read_bytes()
        assert fetch("HEAD", "/examples/pilot/kasko-policy.pdf")[0] == 200
        assert fetch("GET", "/examples/pilot/registry.json")[0] == 404
        assert fetch("GET", "/.env")[0] == 404
        status, result = submit(fetch, DEMO_REQUEST)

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
