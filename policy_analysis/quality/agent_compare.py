"""Сравнить сохранённые учебные прогоны, не оценивая смысл объяснений."""

import json
import sys
from pathlib import Path


def read_run(path):
    lines = Path(path).read_text(encoding="utf-8-sig").splitlines()
    if not lines or lines[-1] not in ("Совпадение всех сценариев: да", "Совпадение всех сценариев: нет"):
        raise ValueError("Нет отметки о завершении прогона")
    try:
        return [json.loads(line) for line in lines[:-1]]
    except json.JSONDecodeError as exc:
        raise ValueError("Некорректная запись прогона") from exc


def compare_runs(runs):
    if not runs or any(not isinstance(run, list) or not run for run in runs):
        raise ValueError("Нет данных прогона")
    normalized = []
    for run in runs:
        by_name = {}
        for item in run:
            if not isinstance(item, dict):
                raise ValueError("Некорректная запись")
            name, match, result, expected = item.get("case"), item.get("match"), item.get("result"), item.get("expected")
            if not isinstance(name, str) or not name.strip() or name in by_name or type(match) is not bool or not isinstance(result, dict) or not isinstance(expected, dict) or expected.get("status") not in ("decided", "insufficient_evidence"):
                raise ValueError("Некорректный или повторный сценарий")
            status, verdict = result.get("status"), result.get("verdict")
            if status == "decided" and isinstance(verdict, dict):
                explanation = verdict.get("reason")
            elif status in ("error", "insufficient_evidence") and verdict is None:
                explanation = result.get("message")
            else:
                raise ValueError("Некорректный результат")
            if not isinstance(explanation, str) or not explanation.strip():
                raise ValueError("Нет объяснения")
            by_name[name] = {"match": match, "status": status, "explanation": explanation, "expected": expected}
        normalized.append(by_name)
    if any(set(run) != set(normalized[0]) for run in normalized[1:]):
        raise ValueError("В прогонах разные наборы сценариев")
    if any(run[name]["expected"] != normalized[0][name]["expected"] for run in normalized[1:] for name in normalized[0]):
        raise ValueError("В прогонах разные ожидания")
    return [{"case": name, "matches": sum(run[name]["match"] for run in normalized), "total": len(normalized), "runs": [run[name] for run in normalized]} for name in normalized[0]]


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    if len(sys.argv) < 3:
        print("Использование: python -m policy_analysis.quality.agent_compare ПРОГОН1 ПРОГОН2 [ПРОГОН3 ...]", file=sys.stderr)
        return 2
    try:
        results = compare_runs([read_run(path) for path in sys.argv[1:]])
    except (OSError, UnicodeError, ValueError):
        print("Не удалось сравнить прогоны: проверьте файлы, завершение и одинаковый набор сценариев.", file=sys.stderr)
        return 2
    for result in results:
        print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
