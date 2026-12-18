"""Check that the pilot auditor's sources include the cross-page condition."""

import json
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest


def test_auditor_keys_card_cites_policy_continuation(monkeypatch):
    checkout = os.getenv("K5_AUDITOR_DIR")
    if not checkout:
        pytest.skip("Set K5_AUDITOR_DIR to the integration checkout")
    directory = Path(checkout).resolve()
    assert (directory / "policy_analysis" / "kasko_audit.py").is_file()
    monkeypatch.syspath_prepend(str(directory))

    from policy_analysis.kasko_audit import audit_kasko
    from policy_analysis.pdf_ingestion import read_policy_pdf

    pilot = directory / "examples" / "pilot"
    continuation = "передачи страховщику обоих комплектов ключей."
    policy = read_policy_pdf(pilot / "kasko-policy.pdf")
    assert continuation in policy.pages[1].text

    model = Mock()
    model.invoke.return_value = SimpleNamespace(content=json.dumps({
        "finding": {
            "type": "coverage_condition",
            "title": "Угон — проверьте оба комплекта ключей",
            "explanation": (
                "При угоне страховщик может отказать в выплате, "
                "если страховщику не переданы оба комплекта ключей."
            ),
            "source_indices": [0, 1],
            "question": None,
        },
    }))
    result = audit_kasko(pilot / "registry.json", "kasko-policy", model)

    assert result["status"] == "ok"
    card, = result["findings"]
    assert any(
        item["source"]["document_id"] == policy.document_id
        and item["source"]["page"] == 2
        and continuation in item["quote"]
        and item["quote"] in policy.pages[1].text
        for item in card["sources"]
    ), "В карточке отсутствует дословное продолжение условия на странице 2 полиса"
