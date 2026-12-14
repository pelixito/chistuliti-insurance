"""Сверка распознавания вида полиса с реестром архива, без модели и сети."""

import argparse
import csv
import json
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from io import TextIOWrapper
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from policy_analysis.agent.product import policy_product
from policy_analysis.pdf_ingestion import PdfInputError, read_policy_pdf_bytes


PRODUCTS = {"КАСКО": "kasko", "ОСАГО": "osago", "ДМС": "dms"}


def _status(archive, record):
    try:
        name = record["PDF"]
        if archive.getinfo(name).file_size > 25 * 1024 * 1024:
            return "error"
        data = archive.read(name)
        if sha256(data).hexdigest() != record["SHA-256"].strip().lower():
            return "error"
        expected = PRODUCTS[record["Вид"]]
        actual = policy_product(read_policy_pdf_bytes(data, name))
        return "matched" if actual == expected else actual
    except (PdfInputError, KeyError, BadZipFile, OSError):
        return "error"


def probe(path):
    report = {"public": Counter(), "synthetic": Counter(), "review": {}}
    with ZipFile(path) as archive, archive.open("contracts.csv") as raw:
        records = list(csv.DictReader(TextIOWrapper(raw, encoding="utf-8-sig", newline="")))
        with ThreadPoolExecutor(max_workers=4) as pool:
            statuses = pool.map(lambda row: _status(archive, row), records)
            for record, status in zip(records, statuses):
                key = record["ID"]
                group = "synthetic" if "SYN" in key or record["Происхождение"] == "Учебный" else "public"
                report[group][status] += 1
                if status != "matched":
                    report["review"][key] = status
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archives", type=Path, nargs="+")
    for path in parser.parse_args().archives:
        print(path.name, json.dumps(probe(path), ensure_ascii=False), flush=True)
