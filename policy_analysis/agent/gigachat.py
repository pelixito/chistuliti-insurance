"""Настройки подключения к GigaChat."""

import os
import re
import secrets

from dataclasses import dataclass
from functools import partial

from gigachat import GigaChat

from policy_analysis.paths import GIGACHAT_CA_PATH


DEFAULT_GIGACHAT_BASE_URL = "https://api.giga.chat/v1"
DEFAULT_GIGACHAT_MODEL = "GigaChat-2-Pro"

# Match only characters safe inside JSON strings so quoted passages survive a round trip.
_PERSONAL_DATA = re.compile(
    r"(?<![\w.+-])(?P<email>[\w.+%-]{1,64}@[\w-]+(?:\.[\w-]+)+)"
    r"|(?<!\w)(?P<phone>(?:\+7|8)[ \u00a0-]*(?:\(\d{3}\)|\d{3})[ \u00a0-]*"
    r"\d{3}[ \u00a0-]*\d{2}[ \u00a0-]*\d{2})(?!\w|[ \u00a0]*(?:₽|руб|р\.|RUB))"
    r"|\bпаспорт(?:а)?(?: РФ)?[ :№-]*(?:серия[ :]*?)?"
    r"(?P<passport>\d{2}[ \u00a0]?\d{2}[ ,\u00a0]*(?:номер|№|N)?[ :\u00a0]*\d{6})(?!\w)"
    r"|\b(?:VIN|ВИН)(?:[- ]код)?[ :№-]*(?P<vin>[A-HJ-NPR-Z0-9]{17})(?!\w)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class HumanMessage:
    content: str
    role = "user"


@dataclass(frozen=True)
class SystemMessage:
    content: str
    role = "system"


class ChatModel:
    def __init__(self, client_factory):
        self.client_factory = client_factory

    def invoke(self, messages):
        prefix = secrets.token_hex(6)
        tokens = {}

        def mask(match):
            value = match[match.lastgroup]
            if value not in tokens:
                tokens[value] = f"[{prefix}_{match.lastgroup}_{len(tokens)}]"
            return match[0][:match.start(match.lastgroup) - match.start()] + tokens[value]

        payload = []
        for message in messages:
            content = message.content
            if message.role == "user":
                content = _PERSONAL_DATA.sub(mask, content)
            payload.append({"role": message.role, "content": content})
        with self.client_factory() as client:
            response = client.chat({"messages": payload, "temperature": 0.0, "max_tokens": 4000})
            reply = response.choices[0].message
        if tokens and isinstance(reply.content, str):
            originals = {token: value for value, token in tokens.items()}
            reply.content = re.sub(
                rf"\[{prefix}_[a-z]+_\d+\]", lambda match: originals.get(match[0], match[0]), reply.content,
            )
        return reply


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
