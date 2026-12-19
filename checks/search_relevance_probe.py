"""Проверка тематики выдачи на локальных коллекциях. Без вызова модели."""

import argparse
import re
from unittest.mock import patch

from policy_analysis import rule_index
from policy_analysis.reference_index import EXAMPLES, search_examples
from policy_analysis.web import search_rules

QUERIES = [
    ('kasko', 'безусловная франшиза', 'безусловн'),
    ('kasko', 'куда обращаться при угоне автомобиля', 'угон|хищен|краж'),
    ('osago', 'европротокол', 'европротокол|без участия.{0,65}(?:полиц|гибдд)'),
    ('osago', 'оформить ДТП без полиции', 'европротокол|без участия.{0,65}(?:полиц|гибдд)'),
    ('osago', 'что делать после ДТП', 'дтп|дорожно.{0,22}происшеств'),
    ('osago', 'страховая премия', 'преми'),
    ('kasko', 'машину украли', 'угон|хищен|краж'),
    ('kasko', 'угон', 'угон|хищен|краж'),
    ('kasko', 'ремонт стекла', 'стекл|стекол'),
    ('kasko', 'франшиза', 'франшиз|собственн.{0,5}участи'),
    ('kasko', 'повреждение от града', r'\bград(а|ом|ин\w*)?\b|стихийн|природн.{0,5}явлен'),
    ('dms', 'лечение зубов', 'зуб|стомат'),
    ('dms', 'вызов врача на дом', r'\bдом(у|ашн\w*)?\b'),
    ('dms', 'госпитализация', 'госпитал|стационар'),
    ('dms', 'лекарства', 'лекарств|медикамент|препарат'),
    ('dms', 'УЗИ', 'узи|ультразвук|ультразвуков'),
    ('kasko', 'что не покрывает полис', 'исключени|не покрыва|не возмеща|не явля'),
    ('kasko', 'как вернуть страховку', 'преми|взнос'),
    ('osago', 'как приготовить борщ', None),
    ('dms', 'погода в Москве', None),
    ('kasko', 'кто выиграл чемпионат мира', None),
    ('osago', 'где купить пиццу', None),
    ('kasko', 'как приготовить борщ в автомобиле', None),
    ('dms', 'как приготовить борщ на дому', None),
    ('dms', 'как скачать майнкрафт', None),
]
# В архивных примерах этих тем нет.
ABSENT = {"европротокол", "оформить ДТП без полиции"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jsonl", action="store_true")
    args = parser.parse_args()
    backend = (patch.object(rule_index.chroma_index, "candidates", return_value=None)
               if args.jsonl else patch.object(rule_index, "_jsonl_records",
                                               side_effect=AssertionError("ChromaDB недоступна")))
    failures = []
    with backend:
        for product, query, pattern in QUERIES:
            rules = search_rules(dict(query=query, insurance_type=product), EXAMPLES.parent / "public-v2")
            examples = search_examples(EXAMPLES, query, product)["results"]
            for group, hits in (("rules", rules), ("examples", examples)):
                expected = bool(pattern) and (group == "rules" or query not in ABSENT)
                if bool(hits) != expected or any(
                    not re.search(pattern or "(?!)", " ".join(hit["text"].lower().replace("ё", "е").split()))
                    for hit in hits
                ):
                    failures.append((query, group))
            print(query, len(rules), len(examples), flush=True)
    if failures:
        raise SystemExit(f"Проверить выдачу {failures}")
    print(f"Проверено запросов в двух коллекциях — {len(QUERIES)}")


if __name__ == "__main__":
    main()
