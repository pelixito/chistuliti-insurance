"""Консольный запуск аудитора КАСКО."""

import argparse
import json
import sys
from io import TextIOWrapper
from pathlib import Path

from policy_analysis.kasko_audit import audit_kasko


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Сверить условия полиса КАСКО с применимыми правилами.")
    parser.add_argument("registry", type=Path, help="Путь к JSON-реестру документов")
    parser.add_argument("policy_id", help="Идентификатор полиса в реестре")
    args = parser.parse_args(argv)
    try:
        result = audit_kasko(args.registry, args.policy_id)
    except (OSError, ValueError) as error:
        print(f"Ошибка входных данных: {error}", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return int(result["status"] in {"model_error", "rejected"})


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, TextIOWrapper):
            stream.reconfigure(encoding="utf-8")
    sys.exit(main())
