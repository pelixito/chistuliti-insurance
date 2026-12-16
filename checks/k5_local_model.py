"""Локальная модель пилота. Отдельный процесс Ollama слушает только 127.0.0.1."""

import os
import socket
import subprocess
import time
from contextlib import contextmanager
from types import SimpleNamespace

import httpx


class LocalModel:
    def __init__(self, client, name):
        models = client.get("/api/tags").raise_for_status().json()["models"]
        entry = next((item for item in models if item["name"] == name), None)
        if not entry or entry.get("remote_host") or "cloud" in name.lower() or not entry.get("size"):
            raise ValueError("Нужна установленная локальная модель Ollama")
        self.name = name
        self.client = client
        self.options = {"num_ctx": 24576, "temperature": 0, "seed": 42, "num_predict": 4000}
        self.settings = {"engine": "ollama-local", "model_digest": entry["digest"],
                         "format": "json", "options": self.options}

    def invoke(self, messages):
        body = {"model": self.name, "stream": False, "format": "json", "options": self.options,
                "messages": [{"role": m.role, "content": m.content} for m in messages]}
        reply = self.client.post("/api/chat", json=body).raise_for_status().json()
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
        with httpx.Client(base_url="http://" + host, trust_env=False, timeout=180) as client:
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
