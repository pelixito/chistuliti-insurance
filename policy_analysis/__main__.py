"""Консольный запуск чтения PDF."""

import argparse
import json
from dataclasses import asdict

from .pdf_ingestion import PdfInputError, read_policy_pdf


def main() -> None:
    parser = argparse.ArgumentParser(description="Извлечь текст из PDF по страницам.")
    parser.add_argument("pdf", help="Путь к PDF или HTTP(S)-ссылка")
    args = parser.parse_args()

    try:
        policy = read_policy_pdf(args.pdf)
    except PdfInputError as error:
        parser.exit(1, f"Ошибка: {error}\n")

    print(json.dumps(asdict(policy), indent=2))


if __name__ == "__main__":
    main()
