"""Команда для демонстрации анализа учебного текстового PDF."""

import json
import sys
from pathlib import Path

from policy_analysis import analyze, read_policy_pages


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 2 or args[1] not in {"hail", "wear", "theft"}:
        print("Использование: python -m policy_analysis.cli.policy_cli ПУТЬ.pdf {hail|wear|theft}", file=sys.stderr)
        return 2
    path = Path(args[0])
    try:
        pages = read_policy_pages(str(path))
    except Exception as exc:
        print(f"Не удалось прочитать PDF: {exc}", file=sys.stderr)
        return 1
    policy = {"id": path.stem, "source_file": path.name, "pages": pages}
    print(json.dumps(analyze(policy, args[1]), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
