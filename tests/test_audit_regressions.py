import base64
import hashlib
import json
import os
import unittest
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from pypdf import PdfWriter

from policy_analysis.analysis import RequestError, analyze
from policy_analysis.agent.gigachat import ChatModel, HumanMessage, PrivateModel, SystemMessage
from policy_analysis.agent.verdict_agent import run_agent
from policy_analysis.document_questions import answer_document_question
from policy_analysis.registry import matches_rule_edition, rule_reference
from policy_analysis.retrieval import select_policy_clauses
from policy_analysis.web import make_server, web_model
from test_policy_analysis import Model
from test_retrieval import policy_with_pages


class Connection:
    def __init__(self, request):
        self.input = BytesIO(request)
        self.output = BytesIO()

    def settimeout(self, timeout):
        pass

    def makefile(self, mode, buffering):
        return self.input

    def sendall(self, data):
        self.output.write(data)


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        with patch("policy_analysis.web.ThreadingHTTPServer", side_effect=lambda address, handler: handler):
            self.model = Mock()
            self.handler = make_server(database_path=Path(directory) / "workspace.sqlite", model_factory=lambda: self.model)
        self.enterContext(patch.object(self.handler, "log_message"))
        self.cookie_a, self.context_a = self.register("account-a")
        self.cookie_b, self.context_b = self.register("account-b")

    def request(self, path, body=None, cookie="", context="", *, public_host=None, origin=None):
        payload = b"" if body is None else json.dumps(body).encode()
        method = "GET" if body is None else "POST"
        headers = [f"{method} {path} HTTP/1.0", f"Host: {public_host or 'localhost:8765'}", "Content-Type: application/json",
                   f"Content-Length: {len(payload)}", f"Cookie: {cookie}", f"X-Workspace-Session: {context}"]
        if origin:
            headers.append("Origin: " + origin)
        connection = Connection(("\r\n".join(headers) + "\r\n\r\n").encode() + payload)
        self.handler(connection, ("127.0.0.1", 0), SimpleNamespace(server_port=8765, public_host=public_host))
        response, _, content = connection.output.getvalue().partition(b"\r\n\r\n")
        return int(response.split()[1]), response.decode().splitlines(), json.loads(content)

    def register(self, login):
        status, headers, _ = self.request("/api/register", {"login": login, "password": "test-me-only"})
        self.assertEqual(status, 200)
        cookie = next(line.split(": ", 1)[1].split(";")[0] for line in headers if line.startswith("Set-Cookie:"))
        return cookie, self.request("/api/session", cookie=cookie)[2]["context"]

    def chat(self):
        buffer = BytesIO()
        writer = PdfWriter()
        writer.add_blank_page(150, 100)
        writer.write(buffer)
        file = {"type": "application/pdf", "__pdfBlob": base64.b64encode(buffer.getvalue()).decode()}
        return {"id": "sample", "name": "Полис", "category": "КАСКО", "file": file}

    def test_unreadable_pdf_is_rejected_before_chat(self):
        body = {"filename": "blank.pdf", "pdf_base64": self.chat()["file"]["__pdfBlob"]}
        status, _, result = self.request("/api/validate-pdf", body, self.cookie_a, self.context_a)
        self.assertEqual(status, 400)
        self.assertIn("PDF", result["message"])
        self.assertNotRegex(result["message"], "Poppler|Tesseract")
        self.model.invoke.assert_not_called()

    def test_old_tab_cannot_write_policy_using_new_accounts_cookie(self):
        policy = {"kind": "policies", "entry": self.chat()}
        self.assertEqual(self.request("/api/workspace", policy, self.cookie_a, self.context_a)[0], 200)
        self.assertEqual(self.request("/api/workspace", policy, self.cookie_b, self.context_a)[0], 409)
        self.assertEqual(self.request("/api/workspace?chat=sample", cookie=self.cookie_b, context=self.context_b)[0], 404)
        own = self.request("/api/workspace?chat=sample", cookie=self.cookie_a, context=self.context_a)
        self.assertEqual(own[2]["file"], policy["entry"]["file"])

    def test_list_omits_files_and_stale_writes_are_rejected_after_delete(self):
        entry = self.chat()
        send = lambda body: self.request("/api/workspace", body, self.cookie_a, self.context_a)
        policy = {"kind": "policies", "entry": entry}
        self.assertEqual(send(policy)[2], {"version": 1})
        summary = self.request("/api/workspace", cookie=self.cookie_a, context=self.context_a)[2]["policies"][0]
        self.assertNotIn("file", summary)
        metadata = {key: value for key, value in entry.items() if key != "file"}
        metadata["name"] = "Новое название"
        self.assertEqual(send({"kind": "policies", "entry": metadata, "version": 1, "keep_attachments": True})[0], 200)
        self.assertEqual(self.request("/api/workspace?chat=sample", cookie=self.cookie_a, context=self.context_a)[2]["file"], entry["file"])
        self.assertEqual(send({**policy, "version": 1})[0], 409)
        self.assertEqual(send({**policy, "version": 2, "remove": True})[0], 200)
        self.assertEqual(send({**policy, "version": 2})[0], 409)

    def test_chat_list_distinguishes_manual_title_from_old_placeholder(self):
        for uid, extra in (("manual", {"autoName": False}), ("old", {})):
            entry = {**self.chat(), "id": uid, "name": "Новый чат", "fileName": "car.pdf", **extra}
            self.assertEqual(self.request("/api/workspace", {"kind": "policies", "entry": entry},
                                          self.cookie_a, self.context_a)[0], 200)
        summaries = self.request("/api/workspace", cookie=self.cookie_a, context=self.context_a)[2]["policies"]
        self.assertEqual({row["id"]: row["autoName"] for row in summaries}, {"manual": False, "old": None})

    def test_busy_analysis_rejects_third_request_and_releases_slots(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier, Event

        ready = Barrier(3, timeout=5)
        release = Event()

        def run(*args):
            ready.wait()
            release.wait(5)
            return {"status": "ok"}

        def request():
            return self.request("/api/analyze", {"mode": "general"}, self.cookie_a, self.context_a)[0]

        with patch("policy_analysis.web.analyze", side_effect=run), ThreadPoolExecutor(2) as pool:
            jobs = [pool.submit(request) for _ in range(2)]
            try:
                ready.wait()
                self.assertEqual(request(), 429)
            finally:
                release.set()
            self.assertEqual([job.result() for job in jobs], [200, 200])
        with patch("policy_analysis.web.analyze", return_value={"status": "ok"}):
            self.assertEqual(request(), 200)

    def test_tunnel_requires_https_origin_and_sets_secure_cookie(self):
        data = {"login": "guest-tunnel", "password": "test-me-only"}
        for origin in (None, "http://demo.example", "https://other.example"):
            status, _, _ = self.request("/api/register", data, public_host="demo.example", origin=origin)
            self.assertEqual(status, 403)
        status, headers, _ = self.request("/api/register", data, public_host="demo.example",
                                          origin="https://demo.example")
        self.assertEqual(status, 200)
        self.assertTrue(any(h.startswith("Set-Cookie:") and "; Secure" in h for h in headers))

    def test_public_demo_does_not_publish_local_examples_by_default(self):
        with patch("policy_analysis.web.search_examples") as search:
            status, _, data = self.request("/api/search-examples?q=test", public_host="demo.example")
            self.assertEqual(status, 200)
            self.assertEqual(data["documents"], 0)
            self.assertEqual(data["results"], [])
            search.assert_not_called()

    def test_preview_does_not_consume_analysis_limit(self):
        page = SimpleNamespace(text="Полис КАСКО")
        with patch("policy_analysis.web.read_uploaded_policy", return_value=SimpleNamespace(pages=[page])):
            for _ in range(14):
                self.assertEqual(self.request("/api/page-text", {"page": 1}, self.cookie_a, self.context_a)[0], 200)
        with patch("policy_analysis.web.analyze", return_value={"status": "ok"}):
            for _ in range(12):
                self.assertEqual(self.request("/api/analyze", {"mode": "general"}, self.cookie_a, self.context_a)[0], 200)
            self.assertEqual(self.request("/api/analyze", {"mode": "general"}, self.cookie_a, self.context_a)[0], 429)
            self.assertEqual(self.request("/api/analyze", {"mode": "general"}, self.cookie_b, self.context_b)[0], 200)

    def test_unrelated_pdf_stops_before_model(self):
        page = SimpleNamespace(text="Математика. Квадратные уравнения и теорема Виета.")
        with patch("policy_analysis.analysis.read_policy_pdf_bytes", return_value=SimpleNamespace(pages=[page])):
            with patch("policy_analysis.web.create_model") as create:
                data = {"filename": "book.pdf", "pdf_base64": "YWJj", "mode": "profile"}
                status, _, body = self.request("/api/privacy", data, self.cookie_a, self.context_a)
                self.assertEqual(status, 400)
                self.assertIn("страхового документа", body["message"])
                create.assert_not_called()

    def test_model_window_expires(self):
        from policy_analysis.web import ModelBudget
        budget = ModelBudget(1)
        with patch("policy_analysis.web.monotonic", side_effect=[0, 59, 60]):
            budget.reserve()
            with self.assertRaises(RequestError) as error:
                budget.reserve()
            self.assertEqual(error.exception.status, 429)
            budget.reserve()

    def test_analysis_requires_session_and_rejects_stale_context(self):
        self.assertEqual(self.request("/api/analyze", {"facts": "Что такое КАСКО?"})[0], 401)
        self.assertEqual(self.request("/api/analyze", {"facts": "Что такое КАСКО?"}, self.cookie_b, self.context_a)[0], 409)

    def test_scoped_scenario_contract_on_analysis_route(self):
        payload = {"mode": "scenario_set", "scenario_kind": "excluded", "previous_scenarios": []}
        policy = policy_with_pages("1. Ущерб от гонок не покрывается.")
        example = "Машина повреждена во время гонки. Это исключение из покрытия."
        with (patch("policy_analysis.web.review_request", return_value=None),
              patch("policy_analysis.analysis.read_uploaded_policy", return_value=policy),
              patch("policy_analysis.document_questions._question_draft", return_value={
                  "excluded": [{"text": example, "index": 0}]}),
              patch("policy_analysis.document_questions.verify_model_answer", return_value=True)):
            status, _, answer = self.request("/api/analyze", payload, self.cookie_a, self.context_a)
            invalid_status, _, _ = self.request("/api/analyze", {**payload, "scenario_kind": "unknown"},
                                                self.cookie_a, self.context_a)
        self.assertEqual(status, 200)
        self.assertEqual(answer["scenario_examples"], [example])
        self.assertEqual(answer["citations"][0]["source"]["page"], 1)
        self.assertEqual(invalid_status, 400)

    def test_general_chat_masks_contacts_without_pdf_review(self):
        send = Mock(return_value=SimpleNamespace(content='{"event_id":"out_of_scope"}'))
        self.model = PrivateModel(send)
        payload = {"mode": "general", "facts": "ООО «Север». Почта test@example.com"}
        for extra in ({"pdf_base64": "pdf"}, {"rules_document": {}}, {"privacy": {}}):
            self.assertGreaterEqual(self.request("/api/analyze", {**payload, **extra}, self.cookie_a, self.context_a)[0], 400)
        send.assert_not_called()
        with patch("policy_analysis.web.review_request") as review:
            self.assertEqual(self.request("/api/analyze", payload, self.cookie_a, self.context_a)[0], 200)
            review.assert_not_called()
        self.assertNotIn("test@example.com", send.call_args.args[0][-1].content)

    def test_preview_requires_matching_session_and_unchanged_input(self):
        self.enterContext(patch("policy_analysis.privacy_review.read_uploaded_policy", return_value=policy_with_pages("ООО «Север»")))
        payload = {"mode": "policy", "filename": "test.pdf", "facts": "ООО «Север». Код Тюльпан."}
        send = lambda body: self.request("/api/analyze", body, self.cookie_a, self.context_a)
        self.assertEqual(send(payload)[0], 409)
        self.assertEqual(self.request("/api/privacy", payload)[0], 401)
        status, _, preview = self.request("/api/privacy", payload, self.cookie_a, self.context_a)
        self.assertEqual(status, 200)
        self.assertIn(["«Север»", "company"], preview["sections"][0]["parts"])
        approved = {**payload, "privacy": {"ticket": preview["ticket"], "manual": ["Тюльпан"]}}
        self.assertEqual(send({**approved, "facts": "Другой текст"})[0], 409)
        self.assertEqual(self.request("/api/analyze", approved, self.cookie_b, self.context_b)[0], 409)
        self.model.invoke.assert_not_called()
        self.model.invoke.return_value = SimpleNamespace(content='{"event_id":"out_of_scope"}')
        self.assertEqual(send(approved)[0], 200)
        sent = self.model.invoke.call_args.args[0][-1].content
        self.assertNotRegex(sent, "Север|Тюльпан")
        self.assertIn("Код", sent)

    def test_preview_includes_uploaded_rules_and_protects_first_question(self):
        payload = {"facts": "Что с кодом Лотос?", "filename": "test.pdf",
                   "rules_document": {"filename": "rules.pdf"}}
        with patch("policy_analysis.privacy_review.read_uploaded_policy",
                   side_effect=[policy_with_pages("Полис"), policy_with_pages("Правила")]):
            status, _, preview = self.request("/api/privacy", payload, self.cookie_a, self.context_a)
        self.assertEqual(status, 200)
        self.assertEqual([s["title"] for s in preview["sections"]],
                         ["Полис · стр. 1", "Правила · стр. 1"])
        self.model.invoke.assert_not_called()
        self.assertEqual(self.request("/api/analyze", payload, self.cookie_a, self.context_a)[0], 409)
        self.model.invoke.return_value = SimpleNamespace(content='{"event_id":"out_of_scope"}')
        payload["privacy"] = {"ticket": preview["ticket"], "manual": ["лотос"]}
        with patch("policy_analysis.privacy_review.read_uploaded_policy", return_value=policy_with_pages("Полис")):
            self.assertEqual(self.request("/api/analyze", payload, self.cookie_a, self.context_a)[0], 200)
        self.assertNotIn("Лотос", self.model.invoke.call_args.args[0][-1].content)

    def stored_policy(self):
        entry = self.chat()
        encoded = entry["file"]["__pdfBlob"]
        digest = hashlib.sha256(base64.b64decode(encoded)).hexdigest()
        from dataclasses import replace
        pdf = replace(policy_with_pages("Полис КАСКО. Код Тюльпан. Город Тула."), document_id=digest)
        self.enterContext(patch("policy_analysis.analysis.read_uploaded_policy", return_value=pdf))
        self.enterContext(patch("policy_analysis.privacy_review.read_uploaded_policy", return_value=pdf))
        self.assertEqual(self.request("/api/workspace", {"kind": "policies", "entry": entry},
                                      self.cookie_a, self.context_a)[0], 200)
        return entry, {"chat_id": entry["id"], "filename": "test.pdf", "pdf_base64": encoded,
                       "mode": "profile", "edit_privacy": True}

    def post(self, path, body):
        status, _, data = self.request(path, body, self.cookie_a, self.context_a)
        self.assertEqual(status, 200, data)
        return data

    def test_saved_masks_survive_login_and_can_be_edited_without_model(self):
        _, edit = self.stored_policy()
        preview = self.post("/api/privacy", edit)
        self.post("/api/privacy/save", {**edit, "privacy": {"ticket": preview["ticket"], "manual": ["Тюльпан"]}})
        self.model.invoke.assert_not_called()
        question = {**edit, "edit_privacy": False, "mode": "policy", "facts": "Что с кодом ТЮЛЬПАН?"}
        other = self.request("/api/privacy", question, self.cookie_b, self.context_b)[2]
        self.assertIn("sections", other)
        self.assertNotIn("reused", other)
        _, headers, _ = self.request("/api/login", {"login": "account-a", "password": "test-me-only"})
        self.cookie_a = next(h.split(": ", 1)[1].split(";")[0] for h in headers if h.startswith("Set-Cookie:"))
        self.context_a = self.request("/api/session", cookie=self.cookie_a)[2]["context"]
        reused = self.post("/api/privacy", question)
        self.assertTrue(reused["reused"])
        self.assertNotIn("sections", reused)
        self.model.invoke.return_value = SimpleNamespace(content='{"event_id":"out_of_scope"}')
        request = {**question, "privacy": {"ticket": reused["ticket"], "manual": []}}
        self.post("/api/analyze", request)
        self.assertNotIn("ТЮЛЬПАН", self.model.invoke.call_args.args[0][-1].content)
        preview = self.post("/api/privacy", edit)
        self.assertEqual(preview["manual"], ["Тюльпан"])
        self.post("/api/privacy/save", {**edit, "privacy": {"ticket": preview["ticket"], "manual": []}})
        self.assertEqual(self.post("/api/privacy", edit)["manual"], [])
        self.assertEqual(self.request("/api/analyze", request, self.cookie_a, self.context_a)[0], 409)
        self.model.invoke.assert_called_once()

    def test_questions_only_require_confirmation_for_new_pdfs(self):
        _, edit = self.stored_policy()
        pdf = {**edit, "mode": "policy", "edit_privacy": False}
        first = {**pdf, "facts": "Что с кодом Тюльпан?"}
        status, _, error = self.request("/api/analyze", first, self.cookie_a, self.context_a)
        self.assertEqual(status, 409)
        self.assertTrue(error["review_required"])
        self.model.invoke.assert_not_called()
        preview = self.post("/api/privacy", pdf)
        self.assertEqual([s["title"] for s in preview["sections"]], ["Полис · стр. 1"])
        self.model.invoke.return_value = SimpleNamespace(content='{"event_id":"out_of_scope"}')
        self.post("/api/analyze", {**first, "privacy": {"ticket": preview["ticket"], "manual": ["Тюльпан"]}})
        for facts in ("Что значит Тюльпан?", "Где указан код Тюльпан?"):
            self.post("/api/analyze", {**pdf, "facts": facts})
            self.assertNotIn("Тюльпан", self.model.invoke.call_args.args[0][-1].content)
        self.assertEqual(self.model.invoke.call_count, 3)
        rules = {"filename": "rules.pdf", "pdf_base64": pdf["pdf_base64"]}
        status, _, error = self.request("/api/analyze", {**first, "rules_document": rules},
                                        self.cookie_a, self.context_a)
        self.assertEqual(status, 409)
        self.assertTrue(error["review_required"])
        self.assertEqual(self.model.invoke.call_count, 3)

    def test_new_rules_only_and_cleanup_after_removing_policy(self):
        entry, edit = self.stored_policy()
        payload = {**edit, "edit_privacy": False, "mode": "policy", "facts": "Что с кодом?"}
        preview = self.post("/api/privacy", payload)
        self.model.invoke.return_value = SimpleNamespace(content='{"event_id":"out_of_scope"}')
        self.post("/api/analyze", {**payload, "privacy": {"ticket": preview["ticket"], "manual": []}})
        self.assertTrue(self.post("/api/privacy", payload)["reused"])
        rules = {"filename": "rules.pdf", "pdf_base64": edit["pdf_base64"]}
        viewed = self.post("/api/privacy", {**edit, "edit_privacy": False, "rules_document": rules})
        self.assertEqual([row["title"] for row in viewed["sections"]], ["Правила · стр. 1"])
        metadata = {k: v for k, v in entry.items() if k != "file"}
        self.post("/api/workspace", {"kind": "policies", "entry": metadata, "version": 1})
        self.post("/api/workspace", {"kind": "policies", "entry": entry, "version": 2})
        self.assertIn("sections", self.post("/api/privacy", payload))

    def test_invalid_attachment_type_is_rejected(self):
        entry = self.chat()
        entry["file"]["type"] = "text/html"
        self.assertEqual(self.request("/api/workspace", {"kind": "policies", "entry": entry},
                                      self.cookie_a, self.context_a)[0], 400)


class VerdictRegressions(unittest.TestCase):
    def test_deductible_in_linked_rules_blocks_payout_and_cites_rules(self):
        policy = policy_with_pages("1. Применяются правила редакции 1.\n2. Ущерб от града покрывается.")
        rules = policy_with_pages("ПРАВИЛА КАСКО\nРедакция 1\n3. Безусловная франшиза составляет 15 000 руб.")
        with patch("policy_analysis.analysis.read_uploaded_policy", side_effect=[policy, rules]):
            result = analyze({"facts": "Град повредил машину. Ущерб 10 000 руб.", "event_id": "hail",
                              "rules_document": {}}, lambda: Model(["confirmed"]))
        self.assertEqual(result["verdict"]["outcome"], "denied")
        self.assertEqual(result["verdict"]["citations"][0]["source"]["document_kind"], "rules")

    def test_release_from_payment_is_retrieved_as_an_exclusion(self):
        policy = policy_with_pages("1. Ущерб от града покрывается.",
                                   "2. Страховщик освобождается от выплаты при участии в соревнованиях.")
        clauses = select_policy_clauses(policy, "hail")
        result = run_agent("hail", "Град повредил автомобиль на соревнованиях.", clauses, Model(["confirmed", "confirmed"]))
        self.assertEqual(result["verdict"]["outcome"], "denied")
        self.assertEqual(result["verdict"]["source"]["clause_number"], "2")

    def test_alternative_loss_amounts_require_clarification(self):
        policy = policy_with_pages("1. Ущерб от града покрывается.",
                                   "2. Безусловная франшиза составляет 15 000 руб.")
        result = run_agent("hail", "Град. Ущерб 10 000 руб. или 20 000 руб.",
                           select_policy_clauses(policy, "hail"), Model(["confirmed"]), ask_questions=True)
        self.assertEqual(result["status"], "insufficient_evidence")
        self.assertIn("сумма ущерба", result["question"])

    def test_zero_limit_blocks_payout(self):
        policy = policy_with_pages("1. Ущерб от града покрывается. Лимит выплаты: 0 руб.")
        result = run_agent("hail", "Град повредил машину.", select_policy_clauses(policy, "hail"), Model(["confirmed"]))
        self.assertEqual(result["verdict"]["outcome"], "denied")

    def test_edition_alone_does_not_override_product_mismatch(self):
        policy = policy_with_pages("ПОЛИС КАСКО\nНеотъемлемой частью договора являются Правила страхования редакции 1.")
        rules = policy_with_pages("Правила ДМС иной компании\nРедакция 1")
        self.assertEqual(rule_reference(policy), (True, "1"))
        self.assertFalse(matches_rule_edition(rules, "1", policy))


class AnswerValidationTests(unittest.TestCase):
    def test_document_and_simulation_reject_a_contradictory_draft(self):
        quote = "Ущерб от града не покрывается."
        policy = policy_with_pages(f"1. {quote}")
        drafts = {
            "document": {"status": "answered", "answer": "Ущерб от града покрывается.",
                         "citations": [{"index": 0, "quote": quote}]},
            "scenario_set": {"covered": [{"index": 0, "text": "Град покрывается."}], "excluded": []},
        }
        for mode, draft in drafts.items():
            with self.subTest(mode=mode):
                payloads = []
                replies = iter([draft, {"approved": False}])

                def invoke(messages):
                    self.assertEqual([message.role for message in messages], ["system", "user"])
                    payloads.append(json.loads(messages[-1].content))
                    return SimpleNamespace(content=json.dumps(next(replies)))

                result = answer_document_question(policy, "Покрытие града", SimpleNamespace(invoke=invoke), mode=mode)
                self.assertEqual(result["status"], "insufficient_evidence")
                self.assertEqual(len(payloads), 1)
                self.assertIn(quote, str(payloads[0]))

    def test_unsupported_model_assessment_cannot_produce_a_verdict(self):
        policy = policy_with_pages("1. Ущерб от града покрывается.")
        def invoke(messages):
            return SimpleNamespace(content=json.dumps({"facts": [
                {"clause_index": 0, "status": "confirmed", "fact": "Оценка модели", "evidence": "Несуществующая цитата"}
            ]}))
        result = run_agent("hail", "Град повредил машину.", select_policy_clauses(policy, "hail"),
                           SimpleNamespace(invoke=invoke), ask_questions=True)
        self.assertIsNone(result["verdict"])

    def test_missing_credentials_are_reported_for_both_timeouts(self):
        with patch.dict(os.environ, {}, clear=True):
            for timeout in (8, 35):
                with self.assertRaises(RequestError) as error:
                    web_model(timeout=timeout)
                self.assertEqual(error.exception.status, 503)

    def test_sdk_receives_separate_roles(self):
        sent = []
        response = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="answer"))])
        class Client:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                pass

            def chat(self, payload):
                sent.extend(payload["messages"])
                return response

        self.assertEqual(ChatModel(Client).invoke([SystemMessage("policy"), HumanMessage("document")]).content, "answer")
        self.assertEqual([item["role"] for item in sent], ["system", "user"])
