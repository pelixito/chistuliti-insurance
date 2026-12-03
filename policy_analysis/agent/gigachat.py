"""Настройки подключения к GigaChat."""

import os

from langchain_gigachat.chat_models import GigaChat

from policy_analysis.paths import GIGACHAT_CA_PATH


DEFAULT_GIGACHAT_BASE_URL = "https://api.giga.chat/v1"
DEFAULT_GIGACHAT_MODEL = "GigaChat-2-Pro"


def create_model(*, timeout=None, max_retries=None):
    return GigaChat(
        credentials=os.environ["GIGACHAT_CREDENTIALS"],
        scope=os.getenv("GIGACHAT_SCOPE", "GIGACHAT_API_PERS"),
        ca_bundle_file=str(GIGACHAT_CA_PATH),
        base_url=os.getenv("GIGACHAT_BASE_URL", "").strip() or DEFAULT_GIGACHAT_BASE_URL,
        model=os.getenv("GIGACHAT_MODEL", "").strip() or DEFAULT_GIGACHAT_MODEL,
        temperature=0,
        timeout=timeout,
        max_retries=max_retries,
    )
