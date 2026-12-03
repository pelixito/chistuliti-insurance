"""Локальный анализ страховых полисов через веб-интерфейс."""

import argparse
import json
import os
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

from dotenv import load_dotenv

from policy_analysis.agent.gigachat import create_model
from policy_analysis.analysis import MAX_PDF_BYTES, MODEL_TIMEOUT, RequestError, analyze
from policy_analysis.paths import GIGACHAT_CA_PATH, PROJECT_ROOT


WEB_ROOT = PROJECT_ROOT / "web"
MAX_REQUEST_BYTES = 4 * ((MAX_PDF_BYTES + 2) // 3) + 32 * 1024
STATIC_PATHS = frozenset({
    "/index.html", "/workspace.html", "/draft.html",
    "/styles.css", "/home.css", "/draft.css", "/app.js", "/home.js", "/draft.js",
    "/assets/brand.svg", "/assets/kasko-canopy.webp", "/assets/kasko-car-lighting.webp",
    "/assets/kasko-road-background.webp", "/assets/policy-desk.webp",
})


def web_model():
    if not os.getenv("GIGACHAT_CREDENTIALS", "").strip():
        raise RequestError(503, "Добавьте GIGACHAT_CREDENTIALS в .env и перезапустите сервер.")
    if not GIGACHAT_CA_PATH.is_file():
        raise RequestError(503, "Не найден сертификат для подключения к GigaChat.")
    return create_model(timeout=MODEL_TIMEOUT, max_retries=0)


def make_server(port=8765, *, model_factory=web_model):
    class Handler(SimpleHTTPRequestHandler):
        timeout = 15

        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(WEB_ROOT), **kwargs)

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
