"""Локальная модель пилота. Отдельный процесс Ollama слушает только 127.0.0.1."""

import os
import socket
import subprocess
import time
from contextlib import contextmanager
from types import SimpleNamespace

import httpx

from policy_analysis.profile import _INSTRUCTIONS as CARD, _GAP_INSTRUCTIONS
from policy_analysis.document_questions import _INSTRUCTIONS as DOCUMENT


def response_format(prompt):
    """Ограничить форму JSON, оставляя выбор вывода за моделью."""
    def obj(**fields):
        return {"type": "object", "properties": fields, "required": list(fields), "additionalProperties": False}

    def rows(entry, limit):
        return {"type": "array", "items": entry, "maxItems": limit}

    text = {"type": "string"}
    citation = obj(index={"type": "integer"}, quote=text)
    if prompt.startswith(CARD):
        row = obj(label=text, value=text, citations=rows(citation, 2))
        groups = {"fields": rows(row, 5), "risks": rows(row, 5)}
        if _GAP_INSTRUCTIONS in prompt:
            groups["coverage_gaps"] = rows(obj(consequence=text, next_step=text, policy=citation, rules=citation), 2)
        return obj(**groups)
    if prompt.startswith(DOCUMENT):
        nullable = {"type": ["string", "null"]}
        return obj(status={"enum": ["answered", "insufficient_evidence"]}, answer=nullable,
                   citations=rows(citation, 8), question=nullable)
    if prompt.startswith("Проверь черновик ответа."):
        return obj(approved={"type": "boolean"})
    return "json"


class LocalModel:
    analysis_budget_seconds = 960
    read_timeout = 300

    def __init__(self, client, name):
        models = client.get("/api/tags").raise_for_status().json()["models"]
        entry = next((item for item in models if item["name"] == name), None)
        if not entry or entry.get("remote_host") or "cloud" in name.lower() or not entry.get("size"):
            raise ValueError("Нужна установленная локальная модель Ollama")
        self.name = name
        self.client = client
        self.options = {"num_ctx": 24576, "temperature": 0, "seed": 42, "num_predict": 6144}
        self.settings = {"engine": "ollama-local", "model_digest": entry["digest"],
                         "profile_limits": {"fields": 5, "risks": 5, "coverage_gaps": 2, "citations_per_row": 2},
                         "format": "json + card/document/review schemas", "options": self.options,
                         "read_timeout": self.read_timeout,
                         "analysis_budget_seconds": self.analysis_budget_seconds}

    def invoke(self, messages):
        body = {"model": self.name, "stream": False, "format": response_format(messages[0].content),
                "options": self.options,
                "messages": [{"role": m.role, "content": m.content} for m in messages]}
        if messages[0].content.startswith(CARD):
            body["messages"][0]["content"] += (
                "\nСоставь короткую карточку. Верни до пяти разных полей и до пяти важных рисков. "
                "Не повторяй выводы. На каждый вывод дай одну или две цитаты. "
                "Цитируй только нужную часть условия с необходимыми оговорками. "
                "Оставляй списки пустыми, когда нет подтверждения."
            )
        reply = self.client.post("/api/chat", json=body).raise_for_status().json()
        if messages[0].content.startswith(CARD):
            print("Карточка, токенов на входе и выходе", reply.get("prompt_eval_count"),
                  reply.get("eval_count"), reply.get("done_reason"), flush=True)
        if reply.get("done_reason") != "stop" or reply["prompt_eval_count"] >= self.options["num_ctx"] - 1:
            raise ValueError("Неполный запрос или ответ локальной модели")
        return SimpleNamespace(content=reply["message"]["content"])


@contextmanager
def local_model(name):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        host = "127.0.0.1:" + str(sock.getsockname()[1])
    env = dict(os.environ, OLLAMA_HOST=host, OLLAMA_NO_CLOUD="1", OLLAMA_NOPRUNE="1",
               OLLAMA_FLASH_ATTENTION="1", OLLAMA_KV_CACHE_TYPE="q8_0", OLLAMA_NUM_PARALLEL="1")
    server = subprocess.Popen(
        ["ollama", "serve"], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    try:
        with httpx.Client(base_url="http://" + host, trust_env=False, timeout=LocalModel.read_timeout) as client:
            for _ in range(60):
                if server.poll() is not None:
                    raise RuntimeError("Не удалось запустить локальную Ollama")
                try:
                    version = client.get("/api/version", timeout=30).raise_for_status().json()["version"]
                    break
                except httpx.ConnectError:
                    time.sleep(0.25)
            else:
                raise TimeoutError("Не удалось подключиться к локальной Ollama")
            model = LocalModel(client, name)
            model.settings["version"] = version
            client.post("/api/chat", json={"model": name, "options": model.options,
                                          "messages": [], "stream": False}).raise_for_status()
            yield model
    finally:
        server.terminate()
        server.wait(timeout=15)
