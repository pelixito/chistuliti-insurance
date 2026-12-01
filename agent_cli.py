"""Запуск учебного агента по JSON с условиями, без PDF-парсера."""

import json
import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from langchain_gigachat.chat_models import GigaChat

from verdict_agent import run_agent


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    if len(sys.argv) != 2:
        print("Использование: python -m agent_cli ПУТЬ_К_JSON", file=sys.stderr)
        return 2
    load_dotenv()
    if not os.getenv("GIGACHAT_CREDENTIALS"):
        print("Не задан GIGACHAT_CREDENTIALS в .env или переменных окружения.", file=sys.stderr)
        return 2
    try:
        data = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
        ca_path = Path(__file__).resolve().parent / "certs" / "russian_trusted_root_ca.pem"
        if not ca_path.is_file():
            print("Не найден файл сертификата для подключения GigaChat.", file=sys.stderr)
            return 2
        model = GigaChat(credentials=os.environ["GIGACHAT_CREDENTIALS"], scope=os.getenv("GIGACHAT_SCOPE", "GIGACHAT_API_PERS"), ca_bundle_file=str(ca_path), base_url="https://gigachat.devices.sberbank.ru/api/v1", model="GigaChat", temperature=0)
        result = run_agent(data["event_id"], data["facts"], data["clauses"], model)
    except (OSError, ValueError, KeyError, TypeError):
        print("Не удалось прочитать входной JSON или настройки агента.", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False))
    return 1 if result["status"] == "error" else 0


if __name__ == "__main__":
    sys.exit(main())
