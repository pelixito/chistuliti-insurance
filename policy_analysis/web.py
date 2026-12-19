"""Локальный анализ страховых полисов через веб-интерфейс."""

import argparse
import hmac
import sqlite3
import json
import os
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import BoundedSemaphore, Lock
from time import monotonic
from urllib.parse import parse_qs, urlsplit
from http.cookies import SimpleCookie

from policy_analysis.privacy_review import PDFReviewRequired, review_request
from policy_analysis.storage import Storage, WorkspaceConflict

from dotenv import load_dotenv

from policy_analysis.agent.gigachat import PrivateModel, create_model
from policy_analysis.agent.index_context import DEFAULT_INDEX, using_index
from policy_analysis.agent.rule_pack import local_links
from policy_analysis.analysis import MAX_PDF_BYTES, MODEL_TIMEOUT, RequestError, analyze, read_uploaded_policy
from policy_analysis.paths import GIGACHAT_CA_PATH, RESOURCE_ROOT, STATE_ROOT
from policy_analysis.rule_index import semantic_search
from policy_analysis.reference_index import EXAMPLES, search_examples
from policy_analysis.public_rules import cached_rule_pdf


WEB_ROOT = RESOURCE_ROOT / "web"
MAX_REQUEST_BYTES = 8 * ((MAX_PDF_BYTES + 2) // 3) + 32 * 1024
RULES_INDEX = DEFAULT_INDEX
STATIC_PATHS = frozenset({
    "/privacy.js", "/privacy.css",
    "/profile.css", "/report.css", "/report.js", "/profile.js", "/citation.js",
    "/index.html", "/workspace.html", "/draft.html",
    "/styles.css", "/sidebar.css", "/composer.css", "/home.css", "/app.js", "/home.js", "/rules.js", "/theme.js",
    "/assets/brand.svg", "/assets/kasko-canopy.webp", "/assets/kasko-car-lighting.webp",
    "/assets/kasko-road-background.webp", "/assets/kasko-spruce.webp", "/assets/policy-desk.webp",
})


class ModelBudget:
    """Общий лимит вызовов модели, включая повторные попытки агента."""

    def __init__(self, limit):
        self.limit = limit
        self.lock = Lock()
        self.calls = []

    def reserve(self):
        with self.lock:
            now = monotonic()
            self.calls = [t for t in self.calls if t > now - 60]
            if len(self.calls) >= self.limit:
                raise RequestError(429, "Лимит GigaChat исчерпан. Повторите через минуту.")
            self.calls.append(now)


MODEL_BUDGET = ModelBudget(60)


class LimitedModel:
    def __init__(self, model):
        self.model = model

    def invoke(self, messages):
        MODEL_BUDGET.reserve()
        return self.model.invoke(messages)


def web_model(*, timeout=MODEL_TIMEOUT):
    if not os.getenv("GIGACHAT_CREDENTIALS", "").strip():
        raise RequestError(503, "Добавьте GIGACHAT_CREDENTIALS в .env и перезапустите сервер.")
    if not GIGACHAT_CA_PATH.is_file():
        raise RequestError(503, "Не найден сертификат для подключения к GigaChat.")
    return LimitedModel(create_model(timeout=timeout, max_retries=0))


def search_rules(payload, directory):
    if not isinstance(payload, dict):
        raise RequestError(400, "Введите поисковый запрос.")
    query = payload.get("query")
    insurance_type = payload.get("insurance_type")
    insurer = payload.get("insurer")
    document_kind = payload.get("document_kind", "rules")
    edition = payload.get("edition")
    registry_ids = payload.get("registry_ids")
    document_ids = payload.get("document_ids")
    if not isinstance(query, str) or not query.strip() or len(query) > 400:
        raise RequestError(400, "Введите запрос длиной до 400 символов.")
    if not any(char.isalnum() for char in query):
        raise RequestError(400, "Введите запрос, содержащий буквы или цифры.")
    if insurance_type not in (None, "kasko", "osago", "dms"):
        raise RequestError(400, "Выберите КАСКО, ОСАГО или ДМС.")
    if insurer is not None and (not isinstance(insurer, str) or len(insurer) > 200):
        raise RequestError(400, "Введите название страховщика длиной до 200 символов.")
    if document_kind not in ("rules", "tariffs"):
        raise RequestError(400, "Выберите правила или тарифы.")
    if edition is not None and (not isinstance(edition, str) or not edition.strip() or len(edition) > 80):
        raise RequestError(400, "Укажите редакцию правил длиной до 80 символов.")
    for ids in (registry_ids, document_ids):
        if ids is not None and (not isinstance(ids, list) or len(ids) > 100 or any(
            not isinstance(item, str) or not item or len(item) > 200 for item in ids
        )):
            raise RequestError(400, "Фильтр документов принимает список идентификаторов.")
    try:
        return semantic_search(
            directory, query.strip(), insurance_type=insurance_type, document_kind=document_kind,
            insurer=(insurer.strip() or None) if insurer is not None else None,
            edition=edition.strip() if edition is not None else None,
            registry_ids=registry_ids, document_ids=document_ids,
        )
    except (OSError, ValueError) as error:
        raise RequestError(503, "Поиск недоступен. Пересоберите локальный индекс правил.") from error


def make_server(port=8765, *, model_factory=web_model, rules_index=RULES_INDEX, database_path=STATE_ROOT / ".data" / "app.sqlite3"):
    storage = Storage(database_path)
    analysis_slots = BoundedSemaphore(2)
    preview_slots = BoundedSemaphore(2)
    login_lock = Lock()
    login_attempts = []
    analysis_attempts = []
    preview_attempts = []

    class Handler(SimpleHTTPRequestHandler):
        timeout = 15

        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(WEB_ROOT), **kwargs)

        def log_request(self, code="-", size="-"):
            if self.path.partition("?")[0] == "/api/search-examples":
                self.log_message("GET /api/search-examples %s", code)
            else:
                super().log_request(code, size)

        def end_headers(self):
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-src blob:; object-src 'none'; frame-ancestors 'none'; base-uri 'none'")
            super().end_headers()

        def send_head(self):
            path = self.path.partition("?")[0]
            if path == "/":
                self.path = "/index.html"
            elif path not in STATIC_PATHS:
                self.send_error(404)
                return None
            return super().send_head()

        def send_json(self, status, payload):
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            if getattr(self, "extra_cookie", None):
                self.send_header("Set-Cookie", self.extra_cookie + ("; Secure" if getattr(self.server, "public_host", None) else ""))
                self.extra_cookie = None
            self.end_headers()
            self.wfile.write(data)

        def token(self):
            cookie = SimpleCookie()
            try:
                cookie.load(self.headers.get("Cookie", ""))
                return cookie["session"].value if "session" in cookie else ""
            except Exception:
                return ""

        @staticmethod
        def session_context(token):
            return hmac.digest(token.encode(), b"workspace-context", "sha256").hex()

        def require_session(self, *, bound=True):
            token = self.token()
            user = storage.user(token)
            if not user:
                raise RequestError(401, "Войдите в аккаунт.")
            context = self.headers.get("X-Workspace-Session", "")
            if bound and (not context.isascii() or not hmac.compare_digest(context, self.session_context(token))):
                raise RequestError(409, "Сессия изменилась. Откройте рабочую область заново.")
            return user

        def do_GET(self):
            if self.path.partition("?")[0] == "/api/search-examples":
                if getattr(self.server, "public_host", None) and not getattr(self.server, "share_examples", False):
                    self.send_json(200, {"documents": 0, "sources": 0, "fragments": 0, "results": []})
                    return
                try:
                    params = parse_qs(urlsplit(self.path).query, max_num_fields=4)
                    query = params.get("q", [""])[0]
                    product = params.get("insurance_type", [None])[0]
                    self.send_json(200, search_examples(EXAMPLES, query, product))
                except (ValueError, KeyError, OSError):
                    self.send_json(400, {"message": "Проверьте запрос и доступность индекса примеров."})
            elif self.path == "/api/session":
                token = self.token()
                user = storage.user(token)
                self.send_json(200, {"login": user[1], "context": self.session_context(token)} if user else {"login": None})
            elif self.path.startswith("/api/verified-rules/"):
                try:
                    # При открытии цитаты в новой вкладке браузер передаёт только cookie.
                    self.require_session(bound=False)
                except RequestError as error:
                    self.send_json(error.status, {"message": str(error)})
                    return
                entry = next((item for item in local_links().values() if item.url == self.path), None)
                data = entry.read_verified() if entry else cached_rule_pdf(Path(self.path).stem)
                if not data:
                    self.send_json(404, {"message": "Эта копия правил недоступна."})
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/pdf")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(data)
            elif urlsplit(self.path).path == "/api/workspace":
                try:
                    user = self.require_session()
                    chat_id = parse_qs(urlsplit(self.path).query).get("chat", [None])[0]
                    if chat_id is None:
                        self.send_json(200, storage.entries(user[0]))
                    else:
                        chat = storage.chat(user[0], chat_id)
                        self.send_json(200, chat) if chat else self.send_json(404, {"message": "Чат не найден."})
                except RequestError as error:
                    self.send_json(error.status, {"message": str(error)})
            else:
                super().do_GET()

        def do_POST(self):
            if self.path in ("/api/register", "/api/login", "/api/logout", "/api/workspace"):
                try:
                    workspace = self.path == "/api/workspace"
                    if workspace or self.path == "/api/logout":
                        user = self.require_session()
                    payload = self.read_request(max_bytes=(160 * 1024 * 1024 if workspace else 8 * 1024))
                    if not isinstance(payload, dict):
                        raise RequestError(400, "Ожидается объект JSON.")
                    if self.path in ("/api/register", "/api/login"):
                        with login_lock:
                            now = monotonic()
                            login_attempts[:] = [t for t in login_attempts if t > now - 60]
                            if len(login_attempts) >= 12:
                                raise RequestError(429, "Слишком много попыток входа. Повторите через минуту.")
                            login_attempts.append(now)
                        token, login = storage.login(payload.get("login"), payload.get("password"), self.path == "/api/register")
                        storage.logout(self.token())
                        self.extra_cookie = f"session={token}; HttpOnly; SameSite=Strict; Path=/; Max-Age=2592000"
                        result = {"login": login}
                    elif self.path == "/api/logout":
                        storage.logout(self.token())
                        self.extra_cookie = "session=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0"
                        result = {"ok": True}
                    else:
                        result = {"version": storage.save(user[0], payload)}
                    self.send_json(200, result)
                except WorkspaceConflict as error:
                    self.send_json(409, {"message": str(error)})
                except (ValueError, RequestError) as error:
                    self.send_json(error.status if isinstance(error, RequestError) else 400, {"message": str(error)})
                except sqlite3.Error:
                    self.send_json(503, {"message": "Хранилище временно недоступно."})
                return
            if self.path not in ("/api/privacy", "/api/privacy/save", "/api/analyze", "/api/validate-pdf", "/api/search-rules", "/api/page-text"):
                self.send_error(404)
                return
            searching = self.path == "/api/search-rules"
            try:
                if searching:
                    payload = self.read_request(max_bytes=8 * 1024)
                    result = {"matches": search_rules(payload, rules_index)}
                    status = 200
                else:
                    user = self.require_session()
                    if self.path in ("/api/page-text", "/api/validate-pdf"):
                        if not preview_slots.acquire(blocking=False):
                            raise RequestError(429, "Предпросмотр занят. Повторите чуть позже.")
                        try:
                            payload = self.read_request()
                            if self.path == "/api/validate-pdf":
                                if not isinstance(payload, dict):
                                    raise RequestError(400, "Выберите PDF.")
                                read_uploaded_policy(payload)
                                self.send_json(200, {"ok": True})
                                return
                            page = payload.get("page") if isinstance(payload, dict) else None
                            if type(page) is not int or page < 1:
                                raise RequestError(400, "Некорректный номер страницы.")
                            policy = read_uploaded_policy(payload)
                            if page > len(policy.pages):
                                raise RequestError(400, "В документе нет такой страницы.")
                            self.send_json(200, {"text": policy.pages[page - 1].text})
                            return
                        finally:
                            preview_slots.release()
                    if not analysis_slots.acquire(blocking=False):
                        raise RequestError(429, "Сервер уже выполняет проверки. Повторите чуть позже.")
                    try:
                        with login_lock:
                            now = monotonic()
                            attempts = preview_attempts if self.path.startswith("/api/privacy") else analysis_attempts
                            attempts[:] = [(uid, time) for uid, time in attempts if time > now - 60]
                            if len(attempts) >= 24 or sum(uid == user[0] for uid, _ in attempts) >= 12:
                                raise RequestError(429, "Слишком много запросов анализа. Повторите через минуту.")
                            attempts.append((user[0], now))
                        payload = self.read_request()
                        if self.path in ("/api/privacy", "/api/privacy/save"):
                            preview = self.path == "/api/privacy"
                            result = review_request(payload, self.token(), preview=preview,
                                                    storage=storage, user_id=user[0], save_only=not preview)
                            self.send_json(200, result)
                            return
                        general = isinstance(payload, dict) and payload.get("mode") == "general"
                        if general:
                            if "pdf_base64" in payload or "rules_document" in payload:
                                raise RequestError(400, "Для вопросов по PDF используйте чат с полисом.")
                            if "privacy" in payload:
                                raise RequestError(409, "Обновите страницу. Для общего чата не нужна проверка PDF.")
                        else:
                            protected = review_request(payload, self.token(), preview=False,
                                                       storage=storage, user_id=user[0])

                        def factory():
                            if model_factory is web_model and payload.get("mode") in ("scenario_set", "profile"):
                                model = web_model(timeout=35)
                            else:
                                model = model_factory()
                            if general:
                                return model
                            send = model.send if isinstance(model, PrivateModel) else model.invoke
                            return PrivateModel(send, protected)

                        payload.pop("event_id", None)
                        with using_index(rules_index):
                            result = analyze(payload, factory)
                    finally:
                        analysis_slots.release()
                    status = 502 if result["status"] == "error" else 200
            except PDFReviewRequired as error:
                status, result = error.status, {"status": "error", "review_required": True, "message": str(error)}
            except RequestError as error:
                status = error.status
                result = {"status": "error", "verdict": None, "message": str(error), "retryable": status in (429, 503)}
            except WorkspaceConflict as error:
                status, result = 409, {"status": "error", "message": str(error), "retryable": True}
            except sqlite3.Error:
                status, result = 503, {"status": "error", "message": "Не удалось прочитать или сохранить замены.", "retryable": True}
            except (OSError, ValueError):
                status = 500
                result = {"status": "error", "verdict": None, "message": "Не удалось обработать запрос."}
            self.send_json(status, result)

        def read_request(self, max_bytes=MAX_REQUEST_BYTES):
            host = self.headers.get("Host", "").lower()
            port = self.server.server_port
            allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
            if port == 80:
                allowed_hosts.update(("127.0.0.1", "localhost"))
            public_host = getattr(self.server, "public_host", None)
            if public_host:
                if host != public_host or self.headers.get("Origin") != f"https://{public_host}":
                    raise RequestError(403, "Откройте сайт по действующей ссылке демонстрации.")
            elif host not in allowed_hosts or self.headers.get("Origin", f"http://{host}") != f"http://{host}":
                raise RequestError(403, "Откройте веб-чат по адресу локального сервера.")
            if self.headers.get_content_type() != "application/json":
                raise RequestError(415, "Ожидается запрос в формате JSON.")
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= max_bytes:
                    raise RequestError(413 if length > max_bytes else 400, "Проверьте размер запроса.")
                return json.loads(self.rfile.read(length))
            except RequestError:
                raise
            except (ValueError, RecursionError) as error:
                raise RequestError(400, "Не удалось прочитать запрос.") from error

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def main():
    parser = argparse.ArgumentParser(description="Запустить локальный страховой чат.")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--rules-index", type=Path, default=RULES_INDEX, help="Каталог индекса публичных правил.")
    options = parser.parse_args()
    load_dotenv(STATE_ROOT / ".env")
    corpus = STATE_ROOT / ".data" / "public-corpus"
    if corpus.is_dir():
        os.environ.setdefault("INSURANCE_DOCUMENTS_ROOT", str(corpus))
    with make_server(options.port, rules_index=options.rules_index) as server:
        print(f"Откройте http://127.0.0.1:{server.server_port}/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
