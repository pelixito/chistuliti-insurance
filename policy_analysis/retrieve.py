"""Консольная подготовка условий и фактов для агента."""

import argparse
import json
import sys
from pathlib import Path

from .agent_bridge import run_k3
from .retrieval import prepare_agent_input


def main() -> None:
    parser = argparse.ArgumentParser(description="Подобрать условия из полиса и применимых правил.")
    parser.add_argument("registry", type=Path, help="Путь к JSON-реестру документов")
    parser.add_argument("policy_id", help="Идентификатор полиса в реестре")
    parser.add_argument("event_id", choices=("hail", "wear", "theft"))
    parser.add_argument("facts", help="Факты события")
    parser.add_argument("--index", type=Path, help="Снимок ChromaDB для ранжирования условий")
    parser.add_argument("--agent-dir", type=Path, help="Папка с веткой агента К3")
    parser.add_argument("--agent-python", default=sys.executable, help="Python с зависимостями К3")
    args = parser.parse_args()
    try:
        result = prepare_agent_input(
            args.registry, args.policy_id, args.event_id, args.facts, index_dir=args.index
        )
        if args.agent_dir:
            result = run_k3(result, args.agent_dir, args.agent_python)
    except (OSError, ValueError) as error:
        parser.exit(1, f"Ошибка: {error}\n")
    print(json.dumps(result, indent=2))
    if result["status"] == "error":
        parser.exit(1)


if __name__ == "__main__":
    main()
