"""Импорт проверенных пар из локального архива с Реестр-150.csv и rules.csv."""

import argparse
import csv
from hashlib import sha256
from io import TextIOWrapper
from pathlib import Path
from tempfile import NamedTemporaryFile
from zipfile import ZipFile

from policy_analysis.agent.rule_pack import LINKS, MAX_BYTES, ROOT, RuleLink
from policy_analysis.registry import normalize_insurer

PRODUCTS = {"КАСКО": "kasko", "ОСАГО": "osago", "ДМС": "dms"}


def _table(archive, name):
    with archive.open(name) as stream, TextIOWrapper(stream, encoding="utf-8-sig", newline="") as text:
        return list(csv.DictReader(text, delimiter=";"))


def _write(path, data):
    with NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        temp.write(data)
    temporary = Path(temp.name)
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def install(source, root=ROOT, copies=()):
    """Сначала проверить весь набор, затем атомарно заменить активный реестр."""
    alternatives = {}
    for value in copies:
        name, digest = value.split("=", 1)
        alternatives.setdefault(name, []).append(digest)
    links = {}
    files = {}
    with ZipFile(source) as archive:
        rows = _table(archive, "rules.csv")
        rules = {"rules/" + row["Файл"]: row for row in rows}
        if len(rules) != len(rows) or len(archive.namelist()) != len(set(archive.namelist())):
            raise ValueError("Повтор файла в архиве или в rules.csv")
        references = {}
        for product in PRODUCTS:
            sheet = product + "-50.csv"
            if sheet not in archive.namelist():
                continue
            for detail in _table(archive, sheet):
                if detail["Статус"] == "Проверено":
                    key = (product, detail["ID полиса"], detail["Файл в rules"])
                    insurer = normalize_insurer(detail["Страховщик и продукт"].partition("•")[0])
                    references.setdefault(key, set()).add((insurer, detail["Точная цитата о правилах"]))
        for row in _table(archive, "Реестр-150.csv"):
            if row["Статус"] != "Проверено" or row["Происхождение"] == "Учебный":
                continue
            key = row["Внешние документы • пути внутри пакета"]
            policy_id = row["SHA-256 договора"].strip().lower()
            record = rules.get(key)
            if policy_id in links or not record or row["ID"] not in {
                item.strip() for item in record["ID исходных документов"].split(",")
            }:
                raise ValueError("Неоднозначная связь в реестре: " + row["ID"])
            name = record["Файл"]
            if Path(name).name != name or not name.lower().endswith(".pdf"):
                raise ValueError("Ожидается имя PDF из каталога rules")
            if archive.getinfo(key).file_size > MAX_BYTES:
                raise ValueError("Слишком большой файл правил: " + name)
            data = archive.read(key)
            digest = sha256(data).hexdigest()
            if digest != record["SHA-256"].strip().lower():
                raise ValueError("Контрольная сумма не совпала: " + name)
            details = references.get((row["Вид"], row["ID"], name), set())
            insurer, reference = next(iter(details)) if len(details) == 1 else ("", "")
            links[policy_id] = RuleLink(product=PRODUCTS[row["Вид"]], name=name, digest=digest,
                                        copies=alternatives.get(name, ()), insurer=insurer, reference=reference)
            files[digest] = data
    if alternatives.keys() - {link.name for link in links.values()}:
        raise ValueError("Дополнительная копия не относится к подтверждённым правилам")
    LINKS.validate_python(links)
    root.mkdir(exist_ok=True, parents=True)
    for digest, data in files.items():
        _write(root / (digest + ".pdf"), data)
    _write(root / "links.json", LINKS.dump_json(links, indent=2))
    return len(links), len(files)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--verified-copy", action="append", default=[], metavar="PDF=SHA256",
                        help="Дополнительная вручную проверенная копия той же редакции для загрузки")
    args = parser.parse_args()
    pairs, documents = install(args.archive, copies=args.verified_copy)
    print(f"Подтверждённых пар: {pairs}. Уникальных PDF правил: {documents}.")
