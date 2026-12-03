"""Настройки подключения к GigaChat."""

import os

from langchain_gigachat.chat_models import GigaChat

from policy_analysis.paths import GIGACHAT_CA_PATH


def create_model(*, timeout=None):
    return GigaChat(
        credentials=os.environ["GIGACHAT_CREDENTIALS"],
        scope=os.getenv("GIGACHAT_SCOPE", "GIGACHAT_API_PERS"),
        ca_bundle_file=str(GIGACHAT_CA_PATH),
        base_url="https://gigachat.devices.sberbank.ru/api/v1",
        model="GigaChat",
        temperature=0,
        timeout=timeout,
    )
