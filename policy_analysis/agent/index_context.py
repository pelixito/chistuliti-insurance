"""Каталог поиска на время обработки одного запроса к агенту."""

from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

from policy_analysis.paths import STATE_ROOT


def default_index(root: Path) -> Path:
    from policy_analysis.rule_index import _read_snapshot

    for name in ("public-v2", "public"):
        directory = root / name
        try:
            snapshot = _read_snapshot(directory)
            if (directory / (snapshot["collection"] + ".jsonl")).is_file():
                return directory
        except (OSError, ValueError):
            continue
    return root / "public"


DEFAULT_INDEX = default_index(STATE_ROOT / ".chroma")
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
