"""Консольная подготовка условий и фактов для агента."""

import argparse
import json
from pathlib import Path

from .retrieval import prepare_agent_input


def main() -> None:
    parser = argparse.ArgumentParser(description="Подобрать условия из полиса и применимых правил.")
    parser.add_argument("registry", type=Path, help="Путь к JSON-реестру документов")
    parser.add_argument("policy_id", help="Идентификатор полиса в реестре")
    parser.add_argument("event_id", choices=("hail", "wear", "theft"))
    parser.add_argument("facts", help="Факты события")
    args = parser.parse_args()
    try:
        result = prepare_agent_input(args.registry, args.policy_id, args.event_id, args.facts)
    except (OSError, ValueError) as error:
        parser.exit(1, f"Ошибка: {error}\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
