"""Повторяемая учебная проверка агента на настоящей модели."""

import json
import os
import sys

from dotenv import load_dotenv

from policy_analysis.agent.verdict_agent import run_agent
from policy_analysis.agent.gigachat import create_model
from policy_analysis.paths import GIGACHAT_CA_PATH, PROJECT_ROOT



def compare_result(case, result):
    """Вернуть список расхождений с ожидаемым результатом."""
    expected = case["expected"]
    problems = []
    if result.get("status") != expected["status"]:
        return ["status"]
    verdict = result.get("verdict")
    if expected["status"] == "insufficient_evidence":
        if verdict is not None:
            problems.append("verdict")
        if not isinstance(result.get("message"), str) or not result["message"].strip():
            problems.append("message")
        return problems
    if not isinstance(verdict, dict):
        return ["verdict"]
    clause = case["clauses"][expected["clause_index"]]
    if verdict.get("outcome") != expected["outcome"]:
        problems.append("outcome")
    if not isinstance(verdict.get("reason"), str) or not verdict["reason"].strip():
        problems.append("reason")
    if result.get("message") is not None:
        problems.append("message")
    for field in ("quote", "source", "limit_rub", "deductible_rub"):
        if field not in verdict or verdict[field] != clause[field]:
            problems.append(field)
    return problems


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    args = sys.argv[1:]
    if args not in ([], ["--text-only"]):
        print("Использование: python -m policy_analysis.quality.agent_check [--text-only]", file=sys.stderr)
        return 2
    text_only = bool(args)
    load_dotenv(PROJECT_ROOT / ".env")
    if not os.getenv("GIGACHAT_CREDENTIALS") or not GIGACHAT_CA_PATH.is_file():
        print("Не найден ключ GIGACHAT_CREDENTIALS или сертификат клиента.", file=sys.stderr)
        return 2
    try:
        cases = json.loads((PROJECT_ROOT / "examples" / "agent-check" / "cases.json").read_text(encoding="utf-8"))
        if not isinstance(cases, list) or not cases:
            raise ValueError("empty cases")
        model = create_model()
        all_ok = True
        for case in cases:
            required_facts = None if text_only else case.get("required_facts")
            result = run_agent(
                case["event_id"], case["facts"], case["clauses"], model, required_facts=required_facts
            )
            problems = compare_result(case, result)
            all_ok = all_ok and not problems
            print(json.dumps({"case": case["name"], "expected": case["expected"], "match": not problems, "differences": problems,
                              "facts_mode": "structured" if required_facts is not None else "text", "result": result},
                             ensure_ascii=False), flush=True)
        print(f"Совпадение всех сценариев: {'да' if all_ok else 'нет'}")
        return 0 if all_ok else 1
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        print("Не удалось прочитать сценарии или настройки проверки.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
