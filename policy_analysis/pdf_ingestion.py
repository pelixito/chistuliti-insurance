"""Извлечение текста полиса или правил с привязкой к страницам PDF."""

import json
import subprocess
import sys
from hashlib import file_digest
from io import BytesIO
from pathlib import Path
from typing import BinaryIO
from urllib.parse import unquote, urlsplit
from urllib.request import urlopen
from zlib import error as ZlibError

from pypdf import PdfReader
from pypdf.errors import PyPdfError

from .clause_references import extract_clause_fragments
from .models import Policy, PolicyPage

_DOWNLOAD_LIMIT = 32 * 1024 * 1024


class PdfInputError(ValueError):
    """PDF нельзя использовать как источник текста."""


def _read_policy(stream: BinaryIO, name: str, url: str | None = None) -> Policy:
    label = url or name
    try:
        reader = PdfReader(stream, strict=True)
        if reader.is_encrypted:
            raise PdfInputError(f"PDF защищён паролем: {label}")
        collected = []
        text_size = 0
        for number, page in enumerate(reader.pages, start=1):
            if number > 500:
                raise PdfInputError("Документ превышает лимит в 500 страниц.")
            text = page.extract_text() or ""
            text_size += len(text)
            if text_size > 1_000_000:
                raise PdfInputError("Извлечённый текст превышает лимит в миллион символов.")
            collected.append(PolicyPage(number, text))
        pages = tuple(collected)
        if not any(page.text.strip() for page in pages):
            raise PdfInputError(f"В PDF нет извлекаемого текста: {label}")
        stream.seek(0)
        document_id = file_digest(stream, "sha256").hexdigest()
    except PdfInputError:
        raise
    except (PyPdfError, ValueError, ZlibError) as error:
        raise PdfInputError(f"Повреждённый или некорректный PDF: {label}") from error

    return Policy(document_id, name, pages, extract_clause_fragments(pages, document_id), url)


def read_policy_pdf_bytes(data: bytes, filename: str) -> Policy:
    """Прочитать PDF, который уже находится в памяти."""
    try:
        result = subprocess.run(
            [sys.executable, "-I", "-c",
             "import runpy, sys; sys.path.insert(0, sys.argv[1]); "
             "runpy.run_module('policy_analysis.pdf_ingestion', run_name='__main__')",
             str(Path(__file__).resolve().parents[1])],
            input=data, capture_output=True, timeout=12, check=True, env={},
        )
        parsed = json.loads(result.stdout)
        document_id = parsed["id"]
        pages = tuple(PolicyPage(index, text) for index, text in enumerate(parsed["pages"], 1))
    except (subprocess.SubprocessError, OSError, ValueError, KeyError) as error:
        raise PdfInputError("Не удалось извлечь текст в пределах установленных лимитов.") from error
    return Policy(document_id, filename, pages, extract_clause_fragments(pages, document_id))


def read_policy_pdf(source: Path | str) -> Policy:
    """Прочитать локальный PDF или скачать его с HTTP(S)-адреса."""
    if isinstance(source, str) and source.lower().startswith(("https://", "http://")):
        try:
            url = urlsplit(source)
            if not url.hostname or url.username is not None or url.password is not None:
                raise ValueError("Некорректный адрес")
            with urlopen(source, timeout=15) as response:
                data = response.read(_DOWNLOAD_LIMIT + 1)
        except (OSError, ValueError) as error:
            raise PdfInputError("Не удалось скачать PDF по указанному URL.") from error
        if len(data) > _DOWNLOAD_LIMIT:
            raise PdfInputError("PDF по URL больше 32 МиБ.")
        name = Path(unquote(url.path)).name or "document.pdf"
        return _read_policy(BytesIO(data), name, source)

    path = Path(source)
    try:
        with path.open("rb") as stream:
            return _read_policy(stream, path.name)
    except OSError as error:
        raise PdfInputError(f"Не удалось открыть или прочитать файл: {path}") from error


def _worker():
    if sys.platform != "win32":
        import resource

        resource.setrlimit(resource.RLIMIT_CPU, (8, 8))
        if sys.platform.startswith("linux"):
            limit = 512 * 1024 * 1024
            resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
    try:
        data = sys.stdin.buffer.read(_DOWNLOAD_LIMIT + 1)
        if len(data) > _DOWNLOAD_LIMIT:
            raise PdfInputError("Слишком большой PDF.")
        policy = _read_policy(BytesIO(data), "document.pdf")
    except PdfInputError:
        sys.exit(1)
    sys.stdout.write(json.dumps({"id": policy.document_id, "pages": [page.text for page in policy.pages]}))


if __name__ == "__main__":
    _worker()
