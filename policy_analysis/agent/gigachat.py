"""Настройки подключения к GigaChat."""

import os
from dataclasses import dataclass
from functools import partial

from gigachat import GigaChat

from policy_analysis.paths import GIGACHAT_CA_PATH
from policy_analysis.privacy import Redactor, _PERSONAL_DATA


DEFAULT_GIGACHAT_BASE_URL = "https://api.giga.chat/v1"
DEFAULT_GIGACHAT_MODEL = "GigaChat-2-Pro"


@dataclass(frozen=True)
class HumanMessage:
    content: str
    role = "user"


@dataclass(frozen=True)
class SystemMessage:
    content: str
    role = "system"


class PrivateModel:
    """Применяет настройки текущей проверки отдельно к каждому вызову."""

    def __init__(self, send, protected=None):
        self.send = send
        self.protected = protected

    def invoke(self, messages):
        redactor = Redactor(self.protected)
        reply = self.send([
            HumanMessage(redactor.mask_message(message.content)) if message.role == "user" else message
            for message in messages
        ])
        if isinstance(reply.content, str):
            reply.content = redactor.restore_message(reply.content)
        return reply


class ChatModel(PrivateModel):
    def __init__(self, client_factory):
        super().__init__(self._send)
        self.client_factory = client_factory

    def _send(self, messages):
        payload = [{"role": message.role, "content": message.content} for message in messages]
        with self.client_factory() as client:
            response = client.chat({"messages": payload, "temperature": 0.0, "max_tokens": 4000})
            return response.choices[0].message


def create_model(*, timeout=None, max_retries=None):
    return ChatModel(partial(
        GigaChat,
        credentials=os.environ["GIGACHAT_CREDENTIALS"],
        scope=os.getenv("GIGACHAT_SCOPE", "GIGACHAT_API_PERS"),
        verify_ssl_certs=True,
        ca_bundle_file=str(GIGACHAT_CA_PATH),
        base_url=os.getenv("GIGACHAT_BASE_URL", "").strip() or DEFAULT_GIGACHAT_BASE_URL,
        model=os.getenv("GIGACHAT_MODEL", "").strip() or DEFAULT_GIGACHAT_MODEL,
        timeout=timeout,
        max_retries=max_retries,
    ))
