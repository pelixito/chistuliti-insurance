"""Пакетный прогон без реальных PDF, ключей и сети."""

import json
import unittest
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
from zipfile import ZipFile

from policy_analysis.analysis import analyze
from test_agent_audit import Recorder
from test_retrieval import policy_with_pages


class ProjectModel(unittest.TestCase):
    def test_duration_log_does_not_expose_payload_or_failure(self):
        from checks.k5_pilot import PilotModel
        from policy_analysis.agent.gigachat import HumanMessage
        client = Mock()
        client.invoke.side_effect = TimeoutError("private")
        with patch("checks.k5_pilot.monotonic", side_effect=[2, 11.25]), patch("builtins.print") as log:
            with self.assertRaises(TimeoutError):
                PilotModel(client).invoke([HumanMessage("private")])
        self.assertIn("9.25", str(log.call_args))
        self.assertNotIn("private", str(log.call_args))

    def test_masking_applies_to_questions_and_nested_passages_without_modifying_input(self):
        from checks.k5_pilot import PilotModel
        from policy_analysis.agent.gigachat import HumanMessage, SystemMessage
        example = ("Пункт 7.5. Цена 10 000 руб. И.И. Тестов, Тестов И. И. 12345678900\n"
                   "Тестова Анна Ивановна. +7 (999) 111-22-33. test@example.org. "
                   "VIN ABCDEFGH123456789. Паспорт 11 22 333444. ул. Примерная, д. 2, кв. 8")
        raw = json.dumps({"passages": [{"text": example}]}, ensure_ascii=False)
        client = Mock()
        messages = [SystemMessage("Инструкция"), HumanMessage(raw), HumanMessage(example)]
        with patch("builtins.print"):
            PilotModel(client).invoke(messages)
        sent = client.invoke.call_args.args[0]
        self.assertEqual(messages[1].content, raw)
        self.assertEqual(sent[0], messages[0])
        self.assertEqual(json.loads(sent[1].content)["passages"][0]["text"], sent[2].content)
        for sample in ("Тестов", "999", "12345678900", "example.org", "ABCDEFGH", "333444", "Примерная"):
            self.assertNotIn(sample, sent[2].content)
        self.assertIn("Пункт 7.5. Цена 10 000 руб.", sent[2].content)

    def test_project_uses_same_factories_as_the_site_and_refuses_other_endpoints(self):
        from checks.k5_pilot import project_models
        from policy_analysis.analysis import WebModel
        with patch("policy_analysis.web.web_model") as create, patch("dotenv.load_dotenv"):
            with patch.dict("os.environ", {"GIGACHAT_BASE_URL": "https://example.test"}):
                with self.assertRaises(ValueError):
                    project_models()
            create.assert_not_called()
            with patch.dict("os.environ", {"GIGACHAT_BASE_URL": ""}):
                name, settings, factory, card_factory = project_models()
                self.assertIn("GigaChat", name)
                self.assertNotIn("credentials", str(settings).lower())
                self.assertEqual(factory().analysis_budget_seconds, 420)
                create.assert_called_with(timeout=60)
                self.assertEqual(card_factory().analysis_budget_seconds, 420)
                create.assert_called_with(timeout=120)
                self.assertEqual(settings["profile_timeout"], 120)
                self.assertEqual(settings["answer_timeout"], 60)
                self.assertEqual(WebModel(factory()).timeout, 60)
                self.assertEqual(WebModel(card_factory(), timeout=35).timeout, 120)
                self.assertEqual(WebModel(Recorder()).timeout, 8)
                self.assertEqual(WebModel(Recorder(), timeout=35).timeout, 35)


class OfflineModel(unittest.TestCase):
    def test_local_format_allows_empty_findings_and_no_answer(self):
        from checks.k5_local_model import response_format
        from policy_analysis.agent.gigachat import SystemMessage
        from policy_analysis.profile import _INSTRUCTIONS, _GAP_INSTRUCTIONS
        from policy_analysis.document_questions import _INSTRUCTIONS as qa

        def schema(prompt):
            return response_format(SystemMessage(prompt).content)["properties"]

        self.assertNotIn("coverage_gaps", schema(_INSTRUCTIONS))
        gaps = schema(_INSTRUCTIONS + _GAP_INSTRUCTIONS)["coverage_gaps"]
        for prompt in (_INSTRUCTIONS, _INSTRUCTIONS + _GAP_INSTRUCTIONS):
            self.assertEqual(schema(prompt)["fields"]["maxItems"], 5)
            self.assertEqual(schema(prompt)["risks"]["maxItems"], 5)
            self.assertEqual(schema(prompt)["risks"]["items"]["properties"]["citations"]["maxItems"], 2)
        self.assertEqual(gaps["maxItems"], 2)
        self.assertEqual(gaps.get("minItems", 0), 0)
        self.assertIn("policy", gaps["items"]["required"])
        self.assertIn("rules", gaps["items"]["required"])
        self.assertIn("insufficient_evidence", schema(qa)["status"]["enum"])
        self.assertEqual(response_format("другой запрос"), "json")

    def test_slow_local_draft_still_gets_review_but_site_deadline_stays(self):
        from checks.k5_local_model import LocalModel
        from policy_analysis.analysis import WebModel
        with patch("policy_analysis.analysis.monotonic", return_value=0) as clock:
            local = LocalModel.__new__(LocalModel)
            local.invoke = Mock(return_value="checked")
            pilot = WebModel(local, timeout=35, budget=75)
            default = WebModel(Recorder(), timeout=35, budget=75)
            clock.return_value = 110
            self.assertEqual(pilot.invoke([]), "checked")
            with self.assertRaises(TimeoutError):
                default.invoke([])
            clock.return_value = 960
            with self.assertRaises(TimeoutError):
                pilot.invoke([])

    def test_only_installed_weights_and_complete_replies(self):
        from checks.k5_local_model import LocalModel
        from policy_analysis.agent.gigachat import HumanMessage
        client = Mock()
        client.get.return_value.raise_for_status.return_value.json.return_value = {
            "models": [{"name": "local:7b", "digest": "1" * 64, "size": 5000000000}]
        }
        with self.assertRaises(ValueError):
            LocalModel(client, "remote:cloud")
        client.post.assert_not_called()
        model = LocalModel(client, "local:7b")
        data = {"message": {"content": "{}"}, "done_reason": "stop", "prompt_eval_count": 40}
        client.post.return_value.raise_for_status.return_value.json.return_value = data
        self.assertEqual(model.invoke([HumanMessage("Пример")]).content, "{}")
        self.assertEqual(client.post.call_args.args[0], "/api/chat")
        data["done_reason"] = "length"
        with self.assertRaises(ValueError):
            model.invoke([HumanMessage("Пример")])


class PolicyOnly(unittest.TestCase):
    def test_baseline_is_internal_and_never_resolves_rules(self):
        policy = policy_with_pages("1. КАСКО. Действуют правила страхования.")
        rules = replace(policy_with_pages("2. Правила. Ущерб от града."), document_id="b" * 64)
        with patch("policy_analysis.analysis.read_uploaded_policy", return_value=policy), patch(
            "policy_analysis.analysis.read_linked_rules", return_value=rules
        ) as resolve, patch("policy_analysis.analysis.lookup_link", side_effect=AssertionError):
            model = Recorder()
            analyze({"mode": "profile"}, lambda: model, policy_only=True)
            self.assertEqual({p["kind"] for p in model.requests[0]["passages"]}, {"policy"})
            with patch("policy_analysis.analysis.select_policy_clauses", return_value=[]) as select:
                analyze({"facts": "Град", "event_id": "hail"}, Recorder, policy_only=True)
                self.assertIsNone(select.call_args.kwargs["linked_rules"])
            resolve.assert_not_called()
        with patch("policy_analysis.analysis.read_uploaded_policy", return_value=policy), patch(
            "policy_analysis.analysis.read_linked_rules", return_value=rules
        ) as resolve:
            analyze({"mode": "profile", "policy_only": True}, Recorder)
            resolve.assert_called_once()


class Pilot(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.path = self.root / "sample.zip"
        self.inputs = {"version": "k5-three-lines-pilot-v2", "sources": {}, "cases": []}
        self.template = {"input_version": self.inputs["version"], "auditor_enabled": None,
                         "configuration": {}, "cases": []}
        for product, prefix in (("КАСКО", "KASKO"), ("ОСАГО", "OSAGO"), ("ДМС", "DMS")):
            names = [prefix + ".pdf"]
            if product != "ОСАГО":
                names.append(prefix + "-rules.pdf")
            for name in names:
                self.inputs["sources"][name] = {"path": "sources/" + name, "sha256": sha256(name.encode()).hexdigest()}
            for i in range(5):
                key = f"{prefix}-{i + 1:02}"
                self.inputs["cases"].append({"id": key, "product": product, "source_files": names,
                                             "question": "Что делать?", "follow_up_facts": "Факт " + key})
                self.template["cases"].append({"id": key, "response": None, "error": None})

    def pack(self):
        from checks.k5_pilot import load_pack
        with ZipFile(self.path, "w") as archive:
            for name in self.inputs["sources"]:
                archive.writestr("sources/" + name, name.encode())
            archive.writestr("cases.json", json.dumps(self.inputs))
            archive.writestr("result-template.json", json.dumps(self.template))
        return load_pack(self.path)

    def test_corrupt_mixed_and_duplicate_inputs_stop_before_inference(self):
        self.template["input_version"] = "v1"
        with self.assertRaises(ValueError):
            self.pack()
        self.template["input_version"] = self.inputs["version"]
        self.template["cases"][1]["id"] = "KASKO-01"
        with self.assertRaises(ValueError):
            self.pack()
        self.template["cases"][1]["id"] = "KASKO-02"
        self.inputs["sources"]["KASKO.pdf"]["sha256"] = "0" * 64
        with self.assertRaises(ValueError):
            self.pack()

    def test_export_checks_pair_and_every_nested_quote_against_its_page(self):
        from checks.k5_pilot import run_batch, validate_pair
        from copy import deepcopy
        bundle = self.pack()
        docs = {name: replace(policy_with_pages("Риск", "Ссылка"), document_id=info["sha256"])
                for name, info in self.inputs["sources"].items()}
        with patch("checks.k5_pilot.analyze", return_value={"status": "insufficient_evidence"}), patch("builtins.print"):
            runs = [run_batch(bundle, enabled, Recorder, {"commit": "same"}) for enabled in (False, True)]
        runs[0]["cases"][-1].update(response=None, error="TimeoutError")
        name = "KASKO-rules.pdf"
        source = dict(document_kind="rules", document_id=docs[name].document_id, source_file=name, page=2)
        quote = {"source": source, "quote": "Ссылка"}
        runs[1]["cases"][0]["response"]["profile"] = {"risks": [{"citations": [quote]}]}
        validate_pair(bundle, docs, *runs)
        for field, value in (("page", 1), ("page", 0), ("page", True), ("document_kind", "policy"),
                             ("source_file", "DMS-rules.pdf"), ("document_id", "x")):
            with self.subTest(field=field), patch.dict(source, {field: value}), self.assertRaises(ValueError):
                validate_pair(bundle, docs, *runs)
        for item, delta in ((quote, {"quote": " "}), (quote, {"source": None}),
                            (runs[0], {"configuration": {}}), (runs[0]["cases"][0], {"id": "wrong"})):
            with patch.dict(item, delta), self.assertRaises(ValueError):
                validate_pair(bundle, docs, *runs)
        for mode, index in ((0, 0), (1, 5), (1, 10)):
            bad = deepcopy(runs)
            bad[mode]["cases"][index]["response"]["answer"] = {"verdict": quote}
            with self.assertRaises(ValueError):
                validate_pair(bundle, docs, *bad)

    def test_two_modes_same_batch_preserve_errors_cards_and_raw_answers(self):
        from checks.k5_pilot import run_batch, save_results
        bundle = self.pack()
        calls = []
        def answer(payload, factory, *, policy_only):
            self.assertEqual("rules_document" in payload, not policy_only and payload["filename"] != "OSAGO.pdf")
            calls.append((policy_only, payload.get("facts")))
            if "mode" in payload:
                return {"status": "ok", "risks": [{"label": "Пример", "citations": [{"quote": "Пример"}]}]}
            if payload["facts"].endswith("DMS-02"):
                raise ValueError("private content")
            return {"status": "answered", "message": "Сырой ответ", "question": "Где?"}

        results = []
        with patch("checks.k5_pilot.analyze", side_effect=answer), patch("builtins.print"):
            for enabled in (False, True):
                result = run_batch(bundle, enabled, Recorder, {"commit": "test"})
                self.assertEqual(result["auditor_enabled"], enabled)
                self.assertEqual(len(result["cases"]), 15)
                response = result["cases"][0]["response"]
                self.assertEqual(response["answer"]["question"], "Где?")
                self.assertEqual(response["profile"]["risks"][0]["citations"][0]["quote"], "Пример")
                self.assertTrue(result["cases"][11]["error"])
                self.assertNotIn("private content", str(result))
                results.append(result)
        self.assertEqual(len(calls), 36)
        self.assertEqual([x for mode, x in calls if mode], [x for mode, x in calls if not mode])
        self.assertIn((True, "Что делать?\n\nФакт KASKO-01"), calls)
        out = self.root / "pilot"
        save_results(out, *results)
        for file, result in zip(("baseline.json", "audited.json"), results):
            self.assertEqual(json.loads((out / file).read_bytes()), result)
        with self.assertRaises(FileExistsError):
            save_results(out, *results)
