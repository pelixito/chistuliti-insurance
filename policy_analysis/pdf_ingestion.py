"""Извлечение текста полиса или правил с привязкой к страницам PDF."""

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
        pages = tuple(
            PolicyPage(number, page.extract_text() or "")
            for number, page in enumerate(reader.pages, start=1)
        )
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
    return _read_policy(BytesIO(data), filename)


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
