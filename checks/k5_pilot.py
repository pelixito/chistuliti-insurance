"""Слепой пилот К5 v2. Без флагов только проверяет входы на компьютере."""

import argparse
import base64
import json
import os
import re
import subprocess
from collections import Counter
from contextlib import contextmanager
from copy import deepcopy
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
from time import monotonic
from unittest.mock import patch
from zipfile import ZipFile

from policy_analysis.analysis import MAX_PDF_BYTES, analyze, read_linked_rules, read_uploaded_policy
from policy_analysis.paths import PROJECT_ROOT, STATE_ROOT
from policy_analysis.agent.gigachat import DEFAULT_GIGACHAT_BASE_URL, DEFAULT_GIGACHAT_MODEL, HumanMessage, _PERSONAL_DATA
from policy_analysis.pdf_ingestion import read_policy_pdf_bytes
from policy_analysis.profile import is_rules_document
from policy_analysis.agent.product import product_scope
from policy_analysis.agent.rule_pack import lookup_link

VERSION = "k5-three-lines-pilot-v2"
PRODUCTS = {"КАСКО": "kasko", "ДМС": "dms", "ОСАГО": "osago"}


def load_pack(path):
    with ZipFile(path) as archive:
        if len(set(archive.namelist())) != len(archive.namelist()):
            raise ValueError("Повтор имён в архиве")
        inputs, template = (json.loads(archive.read(name)) for name in ("cases.json", "result-template.json"))
        cases = inputs["cases"]
        ids = [row["id"] for row in cases]
        if (inputs["version"] != VERSION or template["input_version"] != VERSION
                or len(set(ids)) != 15 or ids != [row["id"] for row in template["cases"]]
                or Counter(c["product"] for c in cases) != {key: 5 for key in PRODUCTS}):
            raise ValueError("Ожидается слепой пакет v2 с 15 уникальными ID и соответствующим шаблоном")
        kits = {}
        for case in cases:
            product, names = case["product"], case["source_files"]
            if (not all(isinstance(case[k], str) and case[k].strip() for k in ("question", "follow_up_facts"))
                    or len(names) != (1 if product == "ОСАГО" else 2) or kits.setdefault(product, names) != names):
                raise ValueError("Проверьте вопрос, факты и комплект PDF")
        files = {name for names in kits.values() for name in names}
        if len(files) != 5 or files != inputs["sources"].keys():
            raise ValueError("Состав источников отличается от указанного в кейсах")
        documents = {}
        for name, info in inputs["sources"].items():
            if (Path(name).name != name or not name.lower().endswith(".pdf") or info["path"] != "sources/" + name
                    or archive.getinfo(info["path"]).file_size > MAX_PDF_BYTES):
                raise ValueError("Некорректный источник")
            data = archive.read(info["path"])
            if sha256(data).hexdigest() != info["sha256"]:
                raise ValueError("Не совпала контрольная сумма PDF")
            documents[name] = {"filename": name, "pdf_base64": base64.b64encode(data).decode("ascii")}
    return inputs, template, documents


def check_sources(bundle):
    inputs, _, documents = bundle
    parsed = {}
    kits = {case["product"]: case["source_files"] for case in inputs["cases"]}
    for product, names in kits.items():
        doc = read_uploaded_policy(documents[names[0]])
        parsed[names[0]] = doc
        if product_scope(doc)[0] != PRODUCTS[product]:
            raise ValueError("Не подтверждён вид страхования")
        if product == "ОСАГО":
            if not is_rules_document(doc):
                raise ValueError("Ожидались правила ОСАГО с бланком")
            continue
        link = lookup_link(doc)
        expected = inputs["sources"][names[1]]["sha256"]
        if not link or link.digest != expected:
            raise ValueError("Проверьте локальный импорт правил для " + product)
        rules = read_linked_rules(doc, {"rules_document": documents[names[1]]})
        if not rules or rules.document_id != expected:
            raise ValueError("Файл правил не принят агентом")
        parsed[names[1]] = rules
    return parsed


_ADDRESS = re.compile(r"\b(?:ул\.|улица\b|кв\.|проспект\b|переулок\b)\s*[^\r\n;]{1,120}", re.I)
_IDENTIFIERS = re.compile(
    r"\b(?:[А-ЯЁ]\.\s*){2}\s*[А-ЯЁ][а-яё-]+|"
    r"\b[А-ЯЁ][а-яё-]+\s+(?:[А-ЯЁ]\.\s*){2}|"
    r"\b[А-ЯЁ][а-яё-]+\s+[А-ЯЁ][а-яё-]+\s+[А-ЯЁ][а-яё-]+(?:вич|вна|ична)\b|"
    r"\b(?:[А-ЯЁ]\.\s*){2}|(?<!\d)\d{9,20}(?!\d)|"
    r"\b[АВЕКМНОРСТУХABEKMHOPCTYX]\s?\d{3}\s?[АВЕКМНОРСТУХABEKMHOPCTYX]{2}\s?\d{2,3}\b|"
    r"\b[A-HJ-NPR-Z0-9]{17}\b|\b\d{3}[- ]\d{3}[- ]\d{3}[ -]\d\d\b"
)


def _redact(value):
    if isinstance(value, dict):
        return {key: _redact(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_redact(item) for item in value]
    if isinstance(value, str):
        masked = _IDENTIFIERS.sub("[скрыто]", _PERSONAL_DATA.sub("[скрыто]", value))
        return _ADDRESS.sub("[скрыто]", masked)
    return value


class PilotModel:
    analysis_budget_seconds = 420

    def __init__(self, client, stage="answer", timeout=None):
        self.client = client
        self.stage = stage
        self.analysis_timeout_seconds = timeout

    def invoke(self, messages):
        safe = []
        for message in messages:
            if message.role == "system":
                safe.append(message)
                continue
            try:
                body = json.loads(message.content)
            except ValueError:
                text = _redact(message.content)
            else:
                text = json.dumps(_redact(body), ensure_ascii=False)
            safe.append(HumanMessage(text))
        start = monotonic()
        try:
            return self.client.invoke(safe)
        finally:
            print("GigaChat", self.stage, f"{monotonic() - start:.2f}s", flush=True)


def project_models():
    from dotenv import load_dotenv
    from policy_analysis.web import web_model

    load_dotenv(STATE_ROOT / ".env")
    endpoint = os.getenv("GIGACHAT_BASE_URL", "").strip() or DEFAULT_GIGACHAT_BASE_URL
    if endpoint.rstrip("/") != DEFAULT_GIGACHAT_BASE_URL:
        raise ValueError("Для пилота разрешён только стандартный адрес GigaChat")
    name = os.getenv("GIGACHAT_MODEL", "").strip() or DEFAULT_GIGACHAT_MODEL
    settings = {"engine": "GigaChat", "temperature": 0, "max_tokens": 4000,
                "masking": "v2", "profile_timeout": 120, "answer_timeout": 60,
                "analysis_budget_seconds": PilotModel.analysis_budget_seconds}
    web_model()  # Проверка настроек до начала обеих серий, без вызова API.

    def create(stage):
        timeout = settings[stage + "_timeout"]
        return PilotModel(web_model(timeout=timeout), stage, timeout)

    return name, settings, lambda: create("answer"), lambda: create("profile")


@contextmanager
def models(args):
    if args.gigachat:
        yield project_models()
    else:
        from checks.k5_local_model import local_model
        with local_model(args.model) as model:
            yield model.name, model.settings, lambda: model, lambda: model


def run_batch(bundle, enabled, factory, config, *, profile_factory=None):
    inputs, template, documents = bundle
    result = deepcopy(template)
    result.update(configuration=config, auditor_enabled=enabled)
    profiles = {}
    for case, row in zip(inputs["cases"], result["cases"], strict=True):
        names = case["source_files"]
        payload = dict(documents[names[0]])
        if enabled and len(names) == 2:
            payload["rules_document"] = documents[names[1]]
        facts = case["question"] + "\n\n" + case["follow_up_facts"]
        row.update(response=None, error=None)
        try:
            if names[0] not in profiles:
                profiles[names[0]] = analyze({**payload, "mode": "profile"}, profile_factory or factory,
                                             policy_only=not enabled)
            card = profiles[names[0]]
            answer = analyze({**payload, "facts": facts}, factory, policy_only=not enabled)
            row["response"] = {"input": facts, "answer": answer, "profile": card,
                               "personal_policy": len(names) == 2, "source_files": names}
            if answer["status"] == "error" or card["status"] == "error":
                row["error"] = "Ошибка ответа" if answer["status"] == "error" else "Ошибка карточки"
        except Exception as error:
            row["error"] = type(error).__name__
        print("B" if enabled else "A", row["id"], row["error"] or answer["status"], flush=True)
    return result


def _citations(value):
    if isinstance(value, dict):
        if "quote" in value or "source" in value:
            yield value
        for item in value.values():
            yield from _citations(item)
    elif isinstance(value, list):
        for item in value:
            yield from _citations(item)


def validate_pair(bundle, documents, baseline, audited):
    inputs, template, _ = bundle
    if baseline["configuration"] != audited["configuration"]:
        raise ValueError("Разные настройки серий")
    for enabled, result in ((False, baseline), (True, audited)):
        if (result.keys() != template.keys() or result["input_version"] != inputs["version"]
                or result["auditor_enabled"] is not enabled):
            raise ValueError("Неверная версия или режим прогона")
        for case, row in zip(inputs["cases"], result["cases"], strict=True):
            response = row["response"]
            if row["id"] != case["id"] or (not response and not row["error"]):
                raise ValueError("Пропуск или перестановка кейсов")
            if response is None:
                continue
            names = case["source_files"]
            if (response["source_files"] != names
                    or response["input"] != case["question"] + "\n\n" + case["follow_up_facts"]):
                raise ValueError("Подменены входные данные")
            allowed = {"policy": names[0]}
            if enabled and len(names) == 2:
                allowed["rules"] = names[1]
            for citation in _citations(response):
                src, text = citation.get("source"), citation.get("quote")
                if not isinstance(src, dict) or not isinstance(text, str) or not text.strip():
                    raise ValueError("Неполная цитата в " + row["id"])
                name = allowed.get(src.get("document_kind"))
                page = src.get("page")
                if (not name or src.get("source_file") != name
                        or src.get("document_id") != documents[name].document_id
                        or type(page) is not int or not 1 <= page <= len(documents[name].pages)
                        or text not in documents[name].pages[page - 1].text):
                    raise ValueError("Не подтверждена цитата в " + row["id"])


def save_results(directory, baseline, audited):
    directory.mkdir(parents=True, exist_ok=False)
    for name, result in (("baseline", baseline), ("audited", audited)):
        (directory / (name + ".json")).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")


def revision():
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=PROJECT_ROOT).decode().strip()

    if git("status", "--porcelain"):
        raise ValueError("Перед сравнением зафиксируйте сборку")
    return git("rev-parse", "HEAD")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--gigachat", action="store_true", help="Отправить проверенные обезличенные данные в GigaChat")
    group.add_argument("--model", help="Диагностика на установленной модели Ollama")
    parser.add_argument("--output", type=Path, help="Новая папка для результатов")
    args = parser.parse_args()
    if bool(args.model or args.gigachat) != bool(args.output):
        parser.error("Для прогона укажите модель и --output вместе")
    if args.output and args.output.exists():
        parser.error("Каталог уже существует")
    bundle = load_pack(args.archive)
    # Один и тот же разбор по полным байтам и имени PDF на все вопросы и оба режима.
    with patch("policy_analysis.analysis.read_policy_pdf_bytes", lru_cache(5)(read_policy_pdf_bytes)):
        documents = check_sources(bundle)
        print("Проверены 15 случаев, 5 PDF, 2 пары, 1 комплект общих правил.", flush=True)
        if not args.output:
            return
        commit = revision()
        with models(args) as (name, settings, factory, profile_factory):
            config = {"commit": commit, "model": name,
                      "rules_corpus": {name: info["sha256"] for name, info in bundle[0]["sources"].items()},
                      "other_settings": {**settings, "input_version": VERSION, "mode": "batch",
                                         "cases_sha256": sha256(json.dumps(bundle[0], sort_keys=True).encode()).hexdigest(),
                                         "baseline": "Только основной PDF, проверка явно невыбранных рисков",
                                         "osago": "Справочный комплект в обоих режимах, выданного полиса нет"}}
            runs = [run_batch(bundle, enabled, factory, config, profile_factory=profile_factory)
                    for enabled in (False, True)]
        if revision() != commit:
            raise RuntimeError("Сборка изменилась во время сравнения")
        validate_pair(bundle, documents, *runs)
        save_results(args.output, *runs)


if __name__ == "__main__":
    main()
