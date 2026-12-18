"""Извлечение текста полиса или правил с привязкой к страницам PDF."""

import json
import shutil
import subprocess
import sys
from collections import Counter
from hashlib import file_digest, sha256
from io import BytesIO
from pathlib import Path
from threading import Lock
from time import monotonic
from typing import BinaryIO
from urllib.parse import unquote, urlsplit
from urllib.request import urlopen
from zlib import error as ZlibError

from pypdf import PdfReader
from pypdf.errors import PyPdfError

from .clause_references import extract_clause_fragments, table_ranges
from .models import Policy, PolicyPage

_DOWNLOAD_LIMIT = 32 * 1024 * 1024
_SCAN_ERROR = ("Для сканов нужен читаемый PDF и локальные Poppler и Tesseract "
               "с языками rus и eng. Попробуйте PDF с текстовым слоем.")
_page_cache: dict[str, tuple[float, tuple[PolicyPage, ...]]] = {}
_cache_lock = Lock()


def _cached_pages(key: str) -> tuple[PolicyPage, ...] | None:
    with _cache_lock:
        now = monotonic()
        for digest, (expiry, _) in list(_page_cache.items()):
            if expiry <= now:
                del _page_cache[digest]
        if key in _page_cache:
            return _page_cache[key][1]
    return None


def _save_pages(key: str, pages: tuple[PolicyPage, ...]) -> None:
    with _cache_lock:
        if len(_page_cache) >= 4 and key not in _page_cache:
            del _page_cache[next(iter(_page_cache))]
        _page_cache[key] = (monotonic() + 120, pages)


class PdfInputError(ValueError):
    """PDF нельзя использовать как источник текста."""


def _page_text(page) -> str:
    text = page.extract_text() or ""
    # Ordinary prose already has a reading order. Try positional extraction
    # only when short lines suggest fields or cells, and require aligned rows.
    short_lines = sum(0 < len(line.strip()) <= 60 for line in text.splitlines())
    if short_lines < 3:
        return text
    try:
        # OCR overlays already provide a logical reading order. Positional
        # extraction of invisible glyphs can lose text in scanned documents.
        resources = page.get("/Resources")
        if resources is None or not resources.get_object().get("/Font"):
            return text
        if page.images.keys():
            stream = page.get_contents()
            if stream is not None and any(
                operator == b"Tr" and operands and operands[0] == 3
                for operands, operator in stream.operations
            ):
                return text
        layout = page.extract_text(extraction_mode="layout") or ""
    except (PyPdfError, ValueError, TypeError, KeyError, AttributeError, NotImplementedError):
        return text
    if table_ranges(layout) and Counter(c for c in layout if not c.isspace()) == Counter(
        c for c in text if not c.isspace()
    ):
        return layout
    return text


def _ocr_page(stream, number, tools):
    renderer, tesseract = tools
    if not renderer or not tesseract:
        raise PdfInputError(_SCAN_ERROR)
    stream.seek(0)
    try:
        image = subprocess.run(
            [renderer, "-gray", "-scale-to", "2100", "-f", str(number), "-l", str(number),
             "-singlefile", "-"],
            input=stream.read(), capture_output=True, timeout=4, check=True, env={},
        )
        result = subprocess.run(
            [tesseract, "stdin", "stdout", "-l", "rus+eng"],
            input=image.stdout, capture_output=True, timeout=8, check=True,
            env={"OMP_THREAD_LIMIT": "1"},
        )
        text = result.stdout.decode("utf-8").strip()
        if not text or b"Failed loading language" in result.stderr:
            raise PdfInputError(_SCAN_ERROR)
        return text
    except (subprocess.SubprocessError, OSError, UnicodeError) as error:
        raise PdfInputError(_SCAN_ERROR) from error


def _read_policy(stream: BinaryIO, name: str, url: str | None = None, *, ocr_tools=None) -> Policy:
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
            text = _page_text(page)
            if ocr_tools and not text.strip() and page.images.keys():
                text = _ocr_page(stream, number, ocr_tools)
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
    if len(data) > _DOWNLOAD_LIMIT:
        raise PdfInputError("Слишком большой PDF.")
    document_id = sha256(data).hexdigest()
    pages = _cached_pages(document_id)
    if pages is None:
        pages = _extract_pages(data)
        _save_pages(document_id, pages)
    return Policy(document_id, filename, pages, extract_clause_fragments(pages, document_id))


def _extract_pages(data: bytes) -> tuple[PolicyPage, ...]:
    tools = [shutil.which(name) or "" for name in ("pdftoppm", "tesseract")]
    try:
        result = subprocess.run(
            [sys.executable, "-I", "-c",
             "import runpy, sys; sys.path.insert(0, sys.argv[1]); "
             "runpy.run_module('policy_analysis.pdf_ingestion', run_name='__main__')",
             str(Path(__file__).resolve().parents[1]), *tools],
            input=data, capture_output=True, timeout=23 if all(tools) else 12, check=True, env={},
        )
        parsed = json.loads(result.stdout)
        if parsed.get("scan_error"):
            raise PdfInputError(_SCAN_ERROR)
        return tuple(PolicyPage(index, text) for index, text in enumerate(parsed["pages"], 1))
    except PdfInputError:
        raise
    except (subprocess.SubprocessError, OSError, ValueError, KeyError) as error:
        raise PdfInputError("Не удалось извлечь текст в пределах установленных лимитов.") from error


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
        policy = _read_policy(BytesIO(data), "document.pdf", ocr_tools=sys.argv[2:4])
    except PdfInputError as error:
        if str(error) == _SCAN_ERROR:
            sys.stdout.write(json.dumps({"scan_error": True}))
            return
        sys.exit(1)
    sys.stdout.write(json.dumps({"pages": [page.text for page in policy.pages]}))


if __name__ == "__main__":
    _worker()
