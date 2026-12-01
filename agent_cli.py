"""Запуск учебного агента по JSON с условиями, без PDF-парсера."""

import json
import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from langchain_gigachat.chat_models import GigaChat

from clause_explain import explain_clauses
from verdict_agent import run_agent


def run_demo(data, model):
    """Вернуть объяснения и вердикт по одному учебному JSON."""
    if not isinstance(data, dict):
        raise ValueError("Нужен JSON-объект")
    event_id = data.get("event_id")
    facts = data.get("facts")
    clauses = data.get("clauses")
    if not isinstance(event_id, str) or not event_id.strip() or not isinstance(facts, str):
        raise ValueError("Нужны непустой event_id и строка фактов")
    if not isinstance(clauses, list):
        raise ValueError("Нужен список условий")
    for clause in clauses:
        if isinstance(clause, dict) and clause.get("kind") in ("coverage", "exclusion"):
            for field in ("limit_rub", "deductible_rub"):
                amount = clause.get(field)
                if field not in clause or (amount is not None and (type(amount) is not int or amount < 0)):
                    raise ValueError(f"{field} должен содержать целую сумму или null")

    explanations = explain_clauses(clauses, model)
    verdict_result = run_agent(event_id, facts, clauses, model)
    if verdict_result["status"] == "error" and all(item["status"] == "error" for item in explanations["items"]):
        status = "error"
    elif explanations["status"] == "partial_error" or verdict_result["status"] == "error":
        status = "partial_error"
    else:
        status = "ok"
    return {
        "status": status,
        "event_id": event_id,
        "source_note": "Учебные условия введены вручную. Сверка с PDF не проводилась.",
        "explanations": explanations,
        "verdict_result": verdict_result,
    }


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    args = sys.argv[1:]
    combined = args[:1] == ["--explain"]
    if combined:
        args = args[1:]
    if len(args) != 1:
        print("Использование: python -m agent_cli [--explain] ПУТЬ_К_JSON", file=sys.stderr)
        return 2
    load_dotenv()
    if not os.getenv("GIGACHAT_CREDENTIALS"):
        print("Не задан GIGACHAT_CREDENTIALS в .env или переменных окружения.", file=sys.stderr)
        return 2
    try:
        data = json.loads(Path(args[0]).read_text(encoding="utf-8"))
        ca_path = Path(__file__).resolve().parent / "certs" / "russian_trusted_root_ca.pem"
        if not ca_path.is_file():
            print("Не найден файл сертификата для подключения GigaChat.", file=sys.stderr)
            return 2
        model = GigaChat(credentials=os.environ["GIGACHAT_CREDENTIALS"], scope=os.getenv("GIGACHAT_SCOPE", "GIGACHAT_API_PERS"), ca_bundle_file=str(ca_path), base_url="https://gigachat.devices.sberbank.ru/api/v1", model="GigaChat", temperature=0)
        if combined:
            result = run_demo(data, model)
        else:
            result = run_agent(data["event_id"], data["facts"], data["clauses"], model)
    except (OSError, ValueError, KeyError, TypeError):
        print("Не удалось прочитать входной JSON или настройки агента.", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2 if combined else None))
    return 1 if result["status"] in ("error", "partial_error") else 0


if __name__ == "__main__":
    sys.exit(main())
