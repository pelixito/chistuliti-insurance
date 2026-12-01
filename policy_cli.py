"""Команда для демонстрации анализа учебного текстового PDF."""

import json
import sys
from pathlib import Path

from pypdf import PdfReader
from policy_analysis import analyze


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 2 or args[1] not in {"hail", "wear", "theft"}:
        print("Использование: python -m policy_cli ПУТЬ.pdf {hail|wear|theft}", file=sys.stderr)
        return 2
    path = Path(args[0])
    try:
        reader = PdfReader(str(path))
        pages = [{"page": i, "text": page.extract_text() or ""} for i, page in enumerate(reader.pages, 1)]
        if not any(page["text"].strip() for page in pages):
            raise ValueError("В PDF не найден извлекаемый текст")
    except Exception as exc:
        print(f"Не удалось прочитать PDF: {exc}", file=sys.stderr)
        return 1
    policy = {"id": path.stem, "source_file": path.name, "pages": pages}
    print(json.dumps(analyze(policy, args[1]), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
