"""Объяснить одно условие из учебного JSON с помощью GigaChat."""

import json
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

from agent_cli import CA_PATH, create_model
from clause_explain import explain_clause, explain_clauses


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    if len(sys.argv) != 3:
        print("Использование: python -m clause_explain_cli ПУТЬ_К_JSON НОМЕР_УСЛОВИЯ_С_НУЛЯ_ИЛИ_all", file=sys.stderr)
        return 2
    load_dotenv(Path(__file__).resolve().parent / ".env")
    if not os.getenv("GIGACHAT_CREDENTIALS") or not CA_PATH.is_file():
        print("Не найден ключ GIGACHAT_CREDENTIALS или сертификат клиента.", file=sys.stderr)
        return 2
    try:
        data = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
        clauses = data["clauses"]
        if sys.argv[2] == "all":
            target = clauses
        else:
            index = int(sys.argv[2])
            if index < 0:
                raise ValueError()
            target = clauses[index]
        model = create_model()
        result = explain_clauses(target, model) if sys.argv[2] == "all" else explain_clause(target, model)
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        print("Не удалось прочитать условие или настройки агента.", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["status"] == "ok" else 1


if __name__ == "__main__":
    sys.exit(main())
