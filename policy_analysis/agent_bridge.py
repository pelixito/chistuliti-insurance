"""Запуск официального CLI К3 с выходом подборщика К2."""

import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from .citations import attach_citations


def run_k3(agent_input: dict, directory: Path, python: str = sys.executable) -> dict:
    """Запустить агент в его рабочей копии и добавить проверенные цитаты."""
    if agent_input["status"] == "insufficient_evidence":
        return {"status": "insufficient_evidence", "verdict": None, "message": agent_input["message"]}
    if agent_input["status"] != "ready":
        raise ValueError("Ожидаются условия со статусом ready.")

    directory = directory.resolve()
    if not (directory / "agent_cli.py").is_file():
        raise ValueError("В указанной папке К3 не найден agent_cli.py.")
    payload = {key: agent_input[key] for key in ("event_id", "facts", "clauses")}
    with TemporaryDirectory() as folder:
        path = Path(folder) / "agent-input.json"
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        try:
            process = subprocess.run(
                [python, "-m", "agent_cli", str(path)], cwd=directory,
                encoding="utf-8", capture_output=True, timeout=180,
            )
        except subprocess.TimeoutExpired as error:
            raise ValueError("Агент К3 не ответил за 180 секунд.") from error
    try:
        result = json.loads(process.stdout)
        if not isinstance(result, dict) or result.get("status") not in {
            "decided", "insufficient_evidence", "error"
        }:
            raise ValueError("Неподдерживаемый ответ К3.")
        if process.returncode == 0 or result["status"] == "error":
            return attach_citations(agent_input, result)
    except (ValueError, KeyError, TypeError) as error:
        detail = process.stderr.strip() or str(error)
        raise ValueError(f"Агент К3 не вернул ожидаемый JSON: {detail}") from error
    raise ValueError(f"Агент К3 завершился с кодом {process.returncode}.")
