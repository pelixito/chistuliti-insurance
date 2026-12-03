"""Локальный веб-интерфейс учебного страхового агента."""

import argparse
import base64
import json
import os
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import PureWindowsPath

from dotenv import load_dotenv

from policy_analysis.agent.gigachat import create_model
from policy_analysis.agent.verdict_agent import run_agent
from policy_analysis.citations import attach_citations
from policy_analysis.pdf_ingestion import PdfInputError, read_policy_pdf_bytes
from policy_analysis.paths import GIGACHAT_CA_PATH, PROJECT_ROOT
from policy_analysis.retrieval import PILOT_EVENTS, prepare_agent_input, select_policy_clauses


WEB_ROOT = PROJECT_ROOT / "web"
PILOT_DIR = PROJECT_ROOT / "examples" / "pilot"
PILOT_REGISTRY = PILOT_DIR / "registry.json"
DEMO_PDFS = {
    f"/examples/pilot/{name}": PILOT_DIR / name
    for name in ("kasko-policy.pdf", "kasko-rules-v1.pdf")
}
MAX_PDF_BYTES = 25 * 1024 * 1024
MAX_REQUEST_BYTES = 4 * ((MAX_PDF_BYTES + 2) // 3) + 32 * 1024
STATIC_PATHS = frozenset({
    "/index.html", "/workspace.html", "/draft.html",
    "/styles.css", "/home.css", "/draft.css", "/app.js", "/home.js", "/draft.js",
    "/assets/policy.jpg", "/assets/demo-chat.jpg",
    "/assets/brand.svg", "/assets/kasko-canopy.webp", "/assets/kasko-car-lighting.webp",
    "/assets/kasko-road-background.webp", "/assets/kasko-road.webp", "/assets/policy-desk.webp",
    *DEMO_PDFS,
})


class RequestError(ValueError):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def web_model():
    if not os.getenv("GIGACHAT_CREDENTIALS", "").strip():
        raise RequestError(503, "Добавьте GIGACHAT_CREDENTIALS в .env и перезапустите сервер.")
    if not GIGACHAT_CA_PATH.is_file():
        raise RequestError(503, "Не найден сертификат для подключения к GigaChat.")
    return create_model(timeout=30)


def analyze(payload, model_factory):
    if not isinstance(payload, dict) or payload.get("event_id") not in PILOT_EVENTS:
        raise RequestError(400, "Выберите событие: град, износ или угон.")
    event_id = payload["event_id"]
    facts = payload.get("facts")
    if not isinstance(facts, str) or not facts.strip() or len(facts) > 4000:
        raise RequestError(400, "Опишите событие. Можно ввести до 4000 символов.")
    facts = facts.strip()

    if "pdf_base64" in payload or "filename" in payload:
        filename = payload.get("filename")
        encoded = payload.get("pdf_base64")
        if not isinstance(filename, str) or not filename or len(filename) > 255 or not isinstance(encoded, str):
            raise RequestError(400, "Выберите PDF и отправьте описание события снова.")
        filename = PureWindowsPath(filename).name
        if not filename.lower().endswith(".pdf"):
            raise RequestError(400, "Выберите файл в формате PDF.")
        try:
            data = base64.b64decode(encoded, validate=True)
        except ValueError as error:
            raise RequestError(400, "Не удалось получить PDF. Выберите файл снова.") from error
        if len(data) > MAX_PDF_BYTES:
            raise RequestError(413, "Выберите PDF до 25 МБ.")
        try:
            policy = read_policy_pdf_bytes(data, filename)
        except PdfInputError as error:
            raise RequestError(400, "Не удалось прочитать PDF. Проверьте текстовый слой и защиту файла.") from error
        incoming = {"status": "ready", "clauses": select_policy_clauses(policy, event_id), "message": None}
    else:
        incoming = prepare_agent_input(PILOT_REGISTRY, "kasko-policy", event_id, facts)

    clauses = incoming["clauses"]
    if not clauses:
        return {"status": "insufficient_evidence", "verdict": None,
                "message": incoming["message"] or "В этом PDF не найдены условия по выбранному событию."}
    result = run_agent(event_id, facts, clauses, model_factory())
    return attach_citations(incoming, result)


def make_server(port=8765, *, model_factory=web_model):
    class Handler(SimpleHTTPRequestHandler):
        timeout = 15

        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(WEB_ROOT), **kwargs)

        def translate_path(self, path):
            demo_pdf = DEMO_PDFS.get(path.partition("?")[0])
            if demo_pdf is not None:
                return str(demo_pdf)
            return super().translate_path(path)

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
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self):
            if self.path != "/api/analyze":
                self.send_error(404)
                return
            try:
                payload = self.read_request()
                result = analyze(payload, model_factory)
                status = 502 if result["status"] == "error" else 200
            except RequestError as error:
                status = error.status
                result = {"status": "error", "verdict": None, "message": str(error)}
            except (OSError, ValueError):
                status = 500
                result = {"status": "error", "verdict": None, "message": "Не удалось обработать запрос."}
            self.send_json(status, result)

        def read_request(self):
            host = self.headers.get("Host", "").lower()
            port = self.server.server_port
            allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
            if port == 80:
                allowed_hosts.update(("127.0.0.1", "localhost"))
            if host not in allowed_hosts or self.headers.get("Origin", f"http://{host}") != f"http://{host}":
                raise RequestError(403, "Откройте веб-чат по адресу локального сервера.")
            if self.headers.get_content_type() != "application/json":
                raise RequestError(415, "Ожидается запрос в формате JSON.")
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= MAX_REQUEST_BYTES:
                    raise RequestError(413 if length > MAX_REQUEST_BYTES else 400, "Проверьте размер запроса.")
                return json.loads(self.rfile.read(length))
            except RequestError:
                raise
            except ValueError as error:
                raise RequestError(400, "Не удалось прочитать запрос.") from error

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def main():
    parser = argparse.ArgumentParser(description="Запустить локальный страховой чат.")
    parser.add_argument("--port", type=int, default=8765)
    options = parser.parse_args()
    load_dotenv(PROJECT_ROOT / ".env")
    with make_server(options.port) as server:
        print(f"Откройте http://127.0.0.1:{server.server_port}/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
