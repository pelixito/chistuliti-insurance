"""Запуск учебного агента по JSON или текстовому PDF."""

import json
import os
import sys
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from zlib import error as ZlibError

from dotenv import load_dotenv
from langchain_gigachat.chat_models import GigaChat
from pypdf.errors import PyPdfError

from clause_explain import explain_clauses
from policy_analysis import clauses_for_event, extract_clauses, read_policy_pages
from quote_verification import verify_quote
from verdict_agent import run_agent


def run_demo(data, model):
    """Вернуть объяснения и вердикт по одному учебному JSON."""
    if not isinstance(data, dict):
        raise ValueError("Нужен JSON-объект")
    event_id = data.get("event_id")
    facts = data.get("facts")
    clauses = data.get("clauses")
    if not isinstance(event_id, str) or not event_id.strip() or not isinstance(facts, str):
        raise ValueError("Нужны непустой event_id и строка фактов")
    if not isinstance(clauses, list):
        raise ValueError("Нужен список условий")
    for clause in clauses:
        if isinstance(clause, dict) and clause.get("kind") in ("coverage", "exclusion"):
            for field in ("limit_rub", "deductible_rub"):
                amount = clause.get(field)
                if field not in clause or (amount is not None and (type(amount) is not int or amount < 0)):
                    raise ValueError(f"{field} должен содержать целую сумму или null")

    explanations = explain_clauses(clauses, model)
    verdict_result = run_agent(event_id, facts, clauses, model)
    if verdict_result["status"] == "error" and all(item["status"] == "error" for item in explanations["items"]):
        status = "error"
    elif explanations["status"] == "partial_error" or verdict_result["status"] == "error":
        status = "partial_error"
    else:
        status = "ok"
    return {
        "status": status,
        "event_id": event_id,
        "source_note": "Учебные условия введены вручную. Сверка с PDF не проводилась.",
        "explanations": explanations,
        "verdict_result": verdict_result,
    }


def run_pdf(path, event_id, facts, model):
    """Проверить учебное событие и сверить цитату с прочитанным PDF."""
    contents = path.read_bytes()
    pages = read_policy_pages(BytesIO(contents))
    policy = {
        "document_id": sha256(contents).hexdigest(),
        "source": path.name,
        "pages": [{"page_number": page["page"], "text": page["text"]} for page in pages],
    }
    return run_parsed_policy(policy, event_id, facts, model)


def run_parsed_policy(policy, event_id, facts, model):
    """Использовать страницы и привязки к пунктам из JSON парсера."""
    document_id = policy["document_id"]
    source_file = policy["source"]
    if not isinstance(document_id, str) or not document_id.strip():
        raise ValueError("Нужен идентификатор PDF")
    if not isinstance(source_file, str) or not source_file.strip():
        raise ValueError("Нужно имя PDF")
    pages = [{"page": page["page_number"], "text": page["text"]} for page in policy["pages"]]
    page_numbers = [page["page"] for page in pages]
    if (not pages or any(type(number) is not int or number < 1 for number in page_numbers)
            or len(set(page_numbers)) != len(page_numbers)
            or any(not isinstance(page["text"], str) for page in pages)):
        raise ValueError("Нужны страницы с уникальными номерами и текстом")
    clauses = clauses_for_event(event_id, extract_clauses(pages))
    if not clauses:
        return {
            "status": "insufficient_evidence",
            "verdict": None,
            "message": "В учебном PDF не найдено распознаваемых условий для этого события.",
        }
    fragments_by_page = {}
    for fragment in policy.get("clause_fragments", []):
        source = fragment["source"]
        number = source["clause_number"]
        if (number is not None and (not isinstance(number, str) or not number.strip())
                or not verify_quote(policy, fragment["text"], source)):
            raise ValueError("Некорректный источник фрагмента")
        fragments_by_page.setdefault(source["page_number"], []).append(fragment)
    for clause in clauses:
        source = clause["source"]
        numbers = {
            fragment["source"]["clause_number"]
            for fragment in fragments_by_page.get(source["page"], [])
            if clause["quote"] in fragment["text"]
        }
        if len(numbers) == 1:
            source["clause_number"] = numbers.pop()

    result = run_agent(event_id, facts, clauses, model)
    verdict = result["verdict"]
    if verdict is None:
        return result

    source = {"document_id": document_id, "page_number": verdict["source"]["page"]}
    if not verify_quote(policy, verdict["quote"], source):
        return {"status": "error", "verdict": None, "message": "Цитата не найдена на указанной странице PDF."}
    verdict["source"] = {**verdict["source"], "document_id": document_id, "source_file": source_file}
    return result


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    args = sys.argv[1:]
    combined = args[:1] == ["--explain"]
    pdf_mode = args[:1] == ["--pdf"]
    parsed_mode = args[:1] == ["--parsed-pdf"]
    if combined:
        args = args[1:]
    if (pdf_mode or parsed_mode) and (len(args) != 4 or args[2] not in {"hail", "wear", "theft"} or not args[3].strip()):
        print("Использование: python -m agent_cli {--pdf ПУТЬ.pdf|--parsed-pdf ПУТЬ.json} {hail|wear|theft} \"Факты события\"", file=sys.stderr)
        return 2
    if not (pdf_mode or parsed_mode) and len(args) != 1:
        print("Использование: python -m agent_cli [--explain] ПУТЬ_К_JSON", file=sys.stderr)
        return 2
    load_dotenv()
    if not os.getenv("GIGACHAT_CREDENTIALS"):
        print("Не задан GIGACHAT_CREDENTIALS в .env или переменных окружения.", file=sys.stderr)
        return 2
    try:
        ca_path = Path(__file__).resolve().parent / "certs" / "russian_trusted_root_ca.pem"
        if not ca_path.is_file():
            print("Не найден файл сертификата для подключения GigaChat.", file=sys.stderr)
            return 2
        model = GigaChat(credentials=os.environ["GIGACHAT_CREDENTIALS"], scope=os.getenv("GIGACHAT_SCOPE", "GIGACHAT_API_PERS"), ca_bundle_file=str(ca_path), base_url="https://gigachat.devices.sberbank.ru/api/v1", model="GigaChat", temperature=0)
        if pdf_mode:
            result = run_pdf(Path(args[1]), args[2], args[3], model)
        elif parsed_mode:
            policy = json.loads(Path(args[1]).read_text(encoding="utf-8"))
            result = run_parsed_policy(policy, args[2], args[3], model)
        else:
            data = json.loads(Path(args[0]).read_text(encoding="utf-8"))
            if combined:
                result = run_demo(data, model)
            else:
                result = run_agent(data["event_id"], data["facts"], data["clauses"], model)
    except (OSError, ValueError, KeyError, TypeError, PyPdfError, ZlibError):
        input_format = "PDF" if pdf_mode else "JSON"
        print(f"Не удалось прочитать входной {input_format} или настройки агента.", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2 if combined else None))
    return 1 if result["status"] in ("error", "partial_error") else 0


if __name__ == "__main__":
    sys.exit(main())
