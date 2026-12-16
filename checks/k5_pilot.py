"""Слепой пилот К5 v2 на локальной модели. Эталоны и внешняя сеть не нужны."""

import argparse
import base64
import json
import subprocess
from collections import Counter
from copy import deepcopy
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from policy_analysis.analysis import MAX_PDF_BYTES, analyze, read_linked_rules, read_uploaded_policy
from policy_analysis.paths import PROJECT_ROOT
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
    kits = {case["product"]: case["source_files"] for case in inputs["cases"]}
    for product, names in kits.items():
        doc = read_uploaded_policy(documents[names[0]])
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


def run_batch(bundle, enabled, factory, config):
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
                profiles[names[0]] = analyze({**payload, "mode": "profile"}, factory, policy_only=not enabled)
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
    parser.add_argument("--model", help="Точное имя уже установленной модели Ollama")
    parser.add_argument("--output", type=Path, help="Новая папка для результатов")
    args = parser.parse_args()
    if bool(args.model) != bool(args.output):
        parser.error("Укажите --model и --output вместе")
    if args.output and args.output.exists():
        parser.error("Каталог уже существует")
    bundle = load_pack(args.archive)
    # Один и тот же разбор по полным байтам и имени PDF на все вопросы и оба режима.
    with patch("policy_analysis.analysis.read_policy_pdf_bytes", lru_cache(5)(read_policy_pdf_bytes)):
        check_sources(bundle)
        print("Проверены 15 случаев, 5 PDF, 2 пары, 1 комплект общих правил.", flush=True)
        if not args.model:
            return
        from checks.k5_local_model import local_model

        commit = revision()
        with local_model(args.model) as model:
            config = {"commit": commit, "model": model.name,
                      "rules_corpus": {name: info["sha256"] for name, info in bundle[0]["sources"].items()},
                      "other_settings": {**model.settings, "input_version": VERSION, "mode": "batch",
                                         "cases_sha256": sha256(json.dumps(bundle[0], sort_keys=True).encode()).hexdigest(),
                                         "baseline": "Только основной PDF, отдельного поиска пробелов нет",
                                         "osago": "Справочный комплект в обоих режимах, выданного полиса нет"}}
            runs = [run_batch(bundle, enabled, lambda: model, config) for enabled in (False, True)]
        if revision() != commit:
            raise RuntimeError("Сборка изменилась во время сравнения")
        save_results(args.output, *runs)


if __name__ == "__main__":
    main()
