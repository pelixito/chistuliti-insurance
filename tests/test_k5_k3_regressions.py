"""Replay observed K3 responses against the selected integration checkout.

Set K5_K3_DIR to the checkout containing verdict_agent.py.
"""

import json
import os
from pathlib import Path
from unittest.mock import Mock

import pytest


@pytest.fixture
def run_agent(monkeypatch):
    checkout = os.getenv("K5_K3_DIR")
    if not checkout:
        pytest.skip("Set K5_K3_DIR to the integration checkout")
    directory = Path(checkout).resolve()
    assert (directory / "verdict_agent.py").is_file(), "K5_K3_DIR must contain verdict_agent.py"
    monkeypatch.syspath_prepend(str(directory))
    from verdict_agent import run_agent

    return run_agent


CLAUSES = [
    {
        "kind": "coverage",
        "quote": "Покрывается ущерб от града. Лимит выплаты 100 000 руб. Франшиза 15 000 руб.",
        "source": {"page": 1, "clause_number": "2.1"},
        "limit_rub": 100000,
        "deductible_rub": 15000,
    }
]


def test_demo_01_sdk_error_cannot_release_unverified_payout(run_agent):
    from gigachat.models import ChatCompletion
    from pydantic import ValidationError

    with pytest.raises(ValidationError) as rejected_response:
        ChatCompletion.model_validate({
            "choices": [{"index": 0, "message": {"content": "Ответ без JSON"}, "finish_reason": "stop"}],
            "created": 0,
            "model": "GigaChat-2",
            "object": "chat.completion",
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        })
    error_fields = {error["loc"] for error in rejected_response.value.errors()}
    assert ("choices", 0, "message", "role") in error_fields
    model = Mock()
    model.invoke.side_effect = [
        Mock(content=json.dumps({
            "status": "decided", "outcome": "payout", "clause_index": 0, "reason": "Град покрывается",
        })),
        rejected_response.value,
    ]

    result = run_agent("hail", "Град подтверждён, ущерб выше франшизы.", CLAUSES, model)

    assert model.invoke.call_count == 2
    assert result["status"] == "error"
    assert result["verdict"] is None


def test_demo_02_preserves_insufficient_evidence_without_creating_verdict(run_agent):
    model = Mock()
    model.invoke.return_value = Mock(content=json.dumps({
        "status": "insufficient_evidence",
        "outcome": None,
        "clause_index": 0,
        "reason": "Размер ущерба по отношению к франшизе неизвестен.",
    }))

    result = run_agent("hail", "Град подтверждён, размер ущерба неизвестен.", CLAUSES, model)

    assert result["status"] == "insufficient_evidence"
    assert result["verdict"] is None
