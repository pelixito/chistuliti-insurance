"""Извлечение текста полиса с привязкой к страницам PDF."""

from hashlib import file_digest
from pathlib import Path
from zlib import error as ZlibError

from pypdf import PdfReader
from pypdf.errors import PyPdfError

from .clause_references import extract_clause_fragments
from .models import Policy, PolicyPage


class PdfInputError(ValueError):
    """PDF нельзя использовать как источник текста."""


def read_policy_pdf(path: Path) -> Policy:
    """Прочитать PDF и сохранить исходную нумерацию страниц с единицы."""
    try:
        with path.open("rb") as stream:
            reader = PdfReader(stream, strict=True)
            if reader.is_encrypted:
                raise PdfInputError(f"PDF защищён паролем: {path}")

            pages = tuple(
                PolicyPage(number, page.extract_text())
                for number, page in enumerate(reader.pages, start=1)
            )
            if not any(page.text.strip() for page in pages):
                raise PdfInputError(f"В PDF нет извлекаемого текста: {path}")

            stream.seek(0)
            document_id = file_digest(stream, "sha256").hexdigest()
    except OSError as error:
        raise PdfInputError(f"Не удалось открыть или прочитать файл: {path}") from error
    except PdfInputError:
        raise
    except (PyPdfError, ValueError, ZlibError) as error:
        raise PdfInputError(f"Повреждённый или некорректный PDF: {path}") from error

    return Policy(
        document_id=document_id,
        source=path.name,
        pages=pages,
        clause_fragments=extract_clause_fragments(pages, document_id),
    )
