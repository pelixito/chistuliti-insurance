"""Локальная диагностика подбора условий без передачи документов в сеть."""

import argparse
import csv
import json
import sys
from collections import Counter
from io import TextIOWrapper
from zipfile import ZipFile

from policy_analysis.pdf_ingestion import PdfInputError, read_policy_pdf_bytes
from policy_analysis.registry import rule_reference
from policy_analysis.retrieval import select_policy_clauses


EVENTS = {
    "accident": "Вчера я столкнулся с другой машиной на перекрёстке. Кто виноват, пока не установили. Будет ли выплата?",
    "parking": "На парковке мне помяли дверь, я не знаю, как это произошло. Это покрывается?",
    "theft": "Машину угнали ночью со двора, оба ключа у меня. Предусмотрена ли выплата?",
    "hail": "Град помял крышу автомобиля. Страховка это покрывает?",
    "vandalism": "Вандалы умышленно поцарапали кузов. Будет ли выплата?",
}


def probe(path):
    with ZipFile(path) as archive, archive.open("kasko-51.csv") as raw:
        for record in csv.DictReader(TextIOWrapper(raw, encoding="utf-8-sig")):
            if record["Происхождение"] != "Опубликованный документ":
                continue
            name = record["PDF в архиве"]
            try:
                if archive.getinfo(name).file_size > 25 * 1024 * 1024:
                    raise PdfInputError("Превышен лимит PDF")
                policy = read_policy_pdf_bytes(archive.read(name), name)
                required, edition = rule_reference(policy)
            except (PdfInputError, KeyError):
                for event in EVENTS:
                    yield {"file": name, "event": event, "status": "pdf_error"}
                continue
            for event, facts in EVENTS.items():
                clauses = select_policy_clauses(policy, event, facts=facts)
                kinds = Counter(c["kind"] for c in clauses)
                if required:
                    status = "rules_required" if edition else "rules_missing"
                elif kinds["coverage"]:
                    status = "coverage"
                else:
                    status = "only_exclusions" if kinds["exclusion"] else "none"
                yield {"file": name, "event": event, "status": status, "pages": len(policy.pages),
                       "coverage": kinds["coverage"], "exclusions": kinds["exclusion"]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive")
    counts = Counter()
    for row in probe(parser.parse_args().archive):
        print(json.dumps(row, ensure_ascii=False))
        counts[row["status"]] += 1
    print(dict(counts), file=sys.stderr)
    sys.exit(1 if not counts or counts["pdf_error"] else 0)
