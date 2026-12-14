"""Каталог поиска на время обработки одного запроса к агенту."""

from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

from policy_analysis.paths import STATE_ROOT


DEFAULT_INDEX = STATE_ROOT / ".chroma" / "public"
_INDEX = ContextVar("rules_index", default=DEFAULT_INDEX)


def current_index() -> Path:
    return _INDEX.get()


@contextmanager
def using_index(directory: Path):
    token = _INDEX.set(directory)
    try:
        yield
    finally:
        _INDEX.reset(token)
