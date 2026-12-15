"""Offline checks for the three-product K5 pilot deliverables."""

import hashlib
import io
import json
import os
from pathlib import Path
import re
import xml.etree.ElementTree as ET
import zipfile

import pytest
from pypdf import PdfReader


PRODUCTS = {"КАСКО": "KASKO", "ОСАГО": "OSAGO", "ДМС": "DMS"}
PILOT_SOURCES = {
    "КАСКО": {"kasko-15.pdf", "MAKS-09.24.pdf"},
    "ОСАГО": {"CBR-2506.pdf"},
    "ДМС": {"DMS-PUB-01.pdf", "MS-3.pdf"},
}
ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def packages():
    directory = Path(os.environ.get("K5_PACKAGE_DIR", ROOT / "output"))
    paths = [directory / name for name in ("k5-blind-run.zip", "k5-etalon-review.zip")]
    if "K5_PACKAGE_DIR" not in os.environ and not any(path.is_file() for path in paths):
        pytest.skip("Set K5_PACKAGE_DIR to the directory containing both K5 pilot ZIPs")
    for path in paths:
        assert path.is_file(), f"Missing K5 package: {path}"
    with zipfile.ZipFile(paths[0]) as blind, zipfile.ZipFile(paths[1]) as review:
        yield blind, review


def workbook_rows(review, product):
    with zipfile.ZipFile(io.BytesIO(review.read(f"Эталон-{product}.ods"))) as workbook:
        document = ET.fromstring(workbook.read("content.xml"))
    return [
        ["".join(cell.itertext()).strip() for cell in row]
        for row in document.findall(".//{*}table-row")
    ]


def normalize_pdf_text(value):
    value = re.sub(r"(?<=[а-яё])[-\u00ad]\s+(?=[а-яё])", "", value, flags=re.I)
    return " ".join(value.split())


def test_blind_package_matches_gold_without_exposing_answers(packages):
    blind, review = packages
    inputs = json.loads(blind.read("cases.json"))
    expected_ids = {f"{prefix}-{i:02}" for prefix in PRODUCTS.values() for i in range(1, 6)}
    by_id = {case["id"]: case for case in inputs["cases"]}
    assert len(inputs["cases"]) == len(by_id) == 15
    assert by_id.keys() == expected_ids
    sources = inputs["sources"]
    assert len(sources) == 5
    assert set(blind.namelist()) == {
        "cases.json", "result-template.json", "README.md",
        *(source["path"] for source in sources.values()),
    }

    template = json.loads(blind.read("result-template.json"))
    assert template["input_version"] == inputs["version"]
    assert template["auditor_enabled"] is None
    assert template["cases"] == [
        {"id": case["id"], "response": None, "error": None} for case in inputs["cases"]
    ]

    for product, prefix in PRODUCTS.items():
        rows = workbook_rows(review, product)[10:15]
        assert len(rows) == 5
        for i, row in enumerate(rows, start=1):
            case = by_id[f"{prefix}-{i:02}"]
            assert set(case) == {
                "id", "product", "event", "source_files", "question", "follow_up_facts",
            }
            assert case["product"] == product
            assert [case["event"], case["question"], case["follow_up_facts"]] == [
                row[1], row[2], row[4],
            ]
            assert case["source_files"] and set(case["source_files"]) <= sources.keys()
            assert row[5].startswith(("Выплата", "Отказ", "Не хватает данных"))


def test_gold_quotes_are_on_cited_pages_of_the_same_pdfs(packages):
    blind, review = packages
    inputs = json.loads(blind.read("cases.json"))
    documents = {}
    for name, metadata in inputs["sources"].items():
        data = blind.read(metadata["path"])
        assert hashlib.sha256(data).hexdigest() == metadata["sha256"]
        assert data == review.read(metadata["path"]), name
        reader = PdfReader(io.BytesIO(data), strict=True)
        documents[name] = [normalize_pdf_text(page.extract_text() or "") for page in reader.pages]

    for product in PRODUCTS:
        checked = 0
        for row in workbook_rows(review, product):
            if len(row) < 8 or not row[7].startswith("«"):
                continue
            references = re.split(r"([\w.-]+\.pdf)", row[6])
            pages = [
                (name, int(page))
                for name, details in zip(references[1::2], references[2::2])
                for page in re.findall(r"стр\.\s*(\d+)", details)
            ]
            assert pages, (product, row[1], row[6])
            for name, page in pages:
                assert name in documents and 1 <= page <= len(documents[name]), (name, page)
            for quote in row[7][1:-1].split("» / «"):
                snippet = normalize_pdf_text(quote)
                assert snippet and any(
                    snippet in documents[name][page - 1] for name, page in pages
                ), (product, row[1], quote, pages)
                checked += 1
        assert checked >= 5, f"No complete set of scenario citations for {product}"


@pytest.mark.parametrize("product", PRODUCTS)
def test_pilot_cases_use_their_own_policy_and_rules(packages, product):
    blind, review = packages
    inputs = json.loads(blind.read("cases.json"))
    expected_sources = PILOT_SOURCES[product]
    for name in expected_sources:
        assert inputs["sources"][name]["path"] == f"sources/{name}"

    cases = {case["id"]: case for case in inputs["cases"]}
    for i, row in enumerate(workbook_rows(review, product)[10:15], start=1):
        case_id = f"{PRODUCTS[product]}-{i:02}"
        files = cases[case_id]["source_files"]
        assert len(files) == len(expected_sources) and set(files) == expected_sources, case_id
        cited_sources = set(re.findall(r"[\w.-]+\.pdf", row[6]))
        assert cited_sources and cited_sources <= expected_sources, (case_id, cited_sources)
