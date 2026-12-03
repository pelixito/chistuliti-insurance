import json
from pathlib import Path
from types import SimpleNamespace

import pytest

import auditor_cli
from policy_analysis import kasko_audit
from policy_analysis.pdf_ingestion import read_policy_pdf

REGISTRY = Path(__file__).resolve().parents[1] / "examples" / "pilot" / "registry.json"


class FakeModel:
    def __init__(self, source_indices=(0, 1)):
        self.payload = {
            "finding": {
                "type": "coverage_condition",
                "title": "Угон — проверьте оба комплекта ключей",
                "explanation": (
                    "При угоне страховщик может отказать в выплате, "
                    "если страховщику не переданы оба комплекта ключей."
                ),
                "source_indices": list(source_indices),
                "question": "Что делать, если один комплект ключей утерян?",
            }
        }
        self.messages = None

    def invoke(self, messages):
        self.messages = messages
        return SimpleNamespace(content=json.dumps(self.payload, ensure_ascii=False))


def test_keys_card_cites_policy_and_applicable_rules_verbatim():
    model = FakeModel()
    result = kasko_audit.audit_kasko(REGISTRY, "kasko-policy", model)

    assert result["status"] == "ok"
    card, = result["findings"]
    assert card["type"] == "coverage_condition"
    assert card["title"] == "Угон — проверьте оба комплекта ключей"
    assert "если страховщику не переданы оба комплекта ключей" in card["explanation"]
    assert card["question"] == model.payload["finding"]["question"]
    coverage, exclusion = card["sources"]
    assert coverage["quote"] == (
        "УЧЕБНЫЙ ПОЛИС КАСКО\nПрименяются правила редакции 1.\n"
        "Угон покрывается. Лимит выплаты 900 000 руб.\nПокрытие предоставляется при условии"
    )
    assert exclusion["quote"] == (
        "12.1. Угон не покрывается, если страховщику не переданы оба комплекта ключей."
    )
    for citation, filename, page, clause_number in (
        (coverage, "kasko-policy.pdf", 1, None),
        (exclusion, "kasko-rules-v1.pdf", 12, "12.1"),
    ):
        pdf = read_policy_pdf(REGISTRY.parent / filename)
        source = citation["source"]
        assert source["source_file"] == filename
        assert source["document_id"] == pdf.document_id
        assert source["page"] == page
        assert source["clause_number"] == clause_number
        assert citation["quote"] in pdf.pages[page - 1].text
    data = json.loads(model.messages[1].content)
    assert "facts" not in data
    assert [fragment["index"] for fragment in data["clauses"]] == [0, 1]


@pytest.mark.parametrize("indices", [(0, 10), (0, -1), (0, True), (0,), (0, 0), (1, 0)])
def test_invalid_or_wrong_role_indices_reject_card(indices):
    result = kasko_audit.audit_kasko(REGISTRY, "kasko-policy", FakeModel(indices))

    assert result["status"] == "rejected"
    assert result["findings"] == []


def test_exclusion_from_unlinked_edition_rejects_card(monkeypatch):
    select_clauses = kasko_audit.select_registered_clauses

    def include_unlinked_edition(*args, **kwargs):
        clauses, missing = select_clauses(*args, **kwargs)
        source = {**clauses[1]["source"], "registry_id": "unlinked-rules"}
        return [*clauses, {**clauses[1], "source": source}], missing

    monkeypatch.setattr(kasko_audit, "select_registered_clauses", include_unlinked_edition)
    result = kasko_audit.audit_kasko(REGISTRY, "kasko-policy", FakeModel((0, 2)))

    assert result["status"] == "rejected"
    assert result["findings"] == []


def test_model_cannot_add_a_guaranteed_payment_to_the_explanation():
    model = FakeModel()
    model.payload["finding"]["explanation"] += " В вашем случае выплата гарантирована."

    result = kasko_audit.audit_kasko(REGISTRY, "kasko-policy", model)

    assert result["status"] == "rejected"
    assert result["findings"] == []


def test_missing_registered_edition_reports_incomplete_without_model():
    model = FakeModel()
    result = kasko_audit.audit_kasko(REGISTRY, "kasko-no-rules", model)

    assert result["status"] == "incomplete"
    assert "kasko-rules-missing" in result["message"]
    assert result["findings"] == []
    assert model.messages is None


@pytest.fixture
def registry_variant(tmp_path):
    registry = json.loads(REGISTRY.read_text(encoding="utf-8"))
    for entry in registry.values():
        entry["source"] = str(REGISTRY.parent / entry["source"])
    return tmp_path / "registry.json", registry


def test_unreadable_rules_pdf_reports_incomplete(registry_variant):
    path, registry = registry_variant
    registry["kasko-rules-v1"]["source"] = "missing.pdf"
    path.write_text(json.dumps(registry), encoding="utf-8")

    result = kasko_audit.audit_kasko(path, "kasko-policy", FakeModel())

    assert result["status"] == "incomplete"
    assert "kasko-rules-v1" in result["message"]
    assert result["findings"] == []


def test_control_policy_without_applicable_exclusion_has_no_keys_card(registry_variant):
    path, registry = registry_variant
    registry["kasko-policy"]["overrides"] = {"kasko-rules-v1": ["12.1"]}
    path.write_text(json.dumps(registry), encoding="utf-8")
    model = FakeModel()

    result = kasko_audit.audit_kasko(path, "kasko-policy", model)

    assert result["status"] == "ok"
    assert result["findings"] == []
    assert model.messages is None


@pytest.mark.parametrize("output", ["не JSON", '{"finding": {}}', ["текстовый блок"], RuntimeError("offline")])
def test_model_errors_are_distinct(output):
    class BrokenModel:
        def invoke(self, messages):
            if isinstance(output, Exception):
                raise output
            return SimpleNamespace(content=output)

    result = kasko_audit.audit_kasko(REGISTRY, "kasko-policy", BrokenModel())

    assert result["status"] == "model_error"
    assert result["findings"] == []


def test_cli_outputs_a_json_card(monkeypatch, capsys):
    monkeypatch.setattr(kasko_audit, "_create_audit_model", FakeModel)

    assert auditor_cli.main([str(REGISTRY), "kasko-policy"]) == 0
    output = json.loads(capsys.readouterr().out)
    assert output["status"] == "ok"
    assert output["findings"][0]["sources"][1]["source"]["clause_number"] == "12.1"
