"""Подсчёт метрик по независимой разметке. Формат описан в docs/agent-metrics.md."""

import argparse
import json
from collections import Counter
from pathlib import Path


DECISIONS = {"payout", "denied"}


def _unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Повтор ключа {key!r}")
        result[key] = value
    return result


def _identifier(value):
    return isinstance(value, str) and bool(value) and value.strip() == value


def _mapping(value, path, expected=None):
    if not isinstance(value, dict) or not all(map(_identifier, value)):
        raise ValueError(f"{path} — нужен объект с непустыми ключами без крайних пробелов")
    if expected is not None and value.keys() != expected:
        raise ValueError(f"{path} — проверьте ключи {sorted(value.keys() ^ expected)}")
    return value


def _findings(values, path, reference=None):
    if not isinstance(values, list) or not all(map(_identifier, values)):
        raise ValueError(f"{path} — нужен список идентификаторов")
    if len(set(values)) != len(values):
        raise ValueError(f"{path} — повтор находки, объедините дубли")
    for key in values:
        if key.startswith("!"):
            if reference is None or not _identifier(key[1:]):
                raise ValueError(f"{path} — недопустимая отметка {key!r}")
        elif reference is not None and key not in reference:
            raise ValueError(f"{path} — нет {key!r} в эталоне, ложные находки помечайте знаком !")


def _review(row, path, gold=None):
    fields = {"exclusions", "gaps", "verdicts"}
    allowed = DECISIONS | {"unknown"}
    if gold is not None:
        fields.add("citations")
        allowed.add("error")
    _mapping(row, path, fields)
    for field in ("exclusions", "gaps"):
        _findings(row[field], f"{path}.{field}", gold[field] if gold is not None else None)
    verdicts = _mapping(row["verdicts"], f"{path}.verdicts",
                        gold["verdicts"].keys() if gold is not None else None)
    for scenario, value in verdicts.items():
        if not isinstance(value, str) or value not in allowed:
            raise ValueError(f"{path}.verdicts.{scenario} — ожидается одно из {sorted(allowed)}")
    if gold is not None:
        citations = _mapping(row["citations"], f"{path}.citations")
        if not all(isinstance(value, bool) for value in citations.values()):
            raise ValueError(f"{path}.citations — допустимы только true и false")


def _aggregate(gold, results, mode):
    _mapping(results, mode, gold.keys())
    counts = Counter()
    for policy, reference in gold.items():
        path = f"{mode}.{policy}"
        row = _mapping(results[policy], path)
        if "error" in row:
            if len(row) != 1 or not isinstance(row["error"], str) or not row["error"].strip():
                raise ValueError(f"{path} — при сбое полиса укажите только непустое поле error")
            counts["policy_errors"] += 1
            row = {"exclusions": [], "gaps": [], "verdicts": {}, "citations": {}}
        else:
            _review(row, path, reference)

        counts["extracted"] += len(row["exclusions"])
        counts["correct"] += len(set(row["exclusions"]).intersection(reference["exclusions"]))
        counts["warnings"] += len(row["gaps"])
        counts["found"] += len(set(row["gaps"]).intersection(reference["gaps"]))
        counts["references"] += len(row["citations"])
        counts["valid"] += sum(row["citations"].values())
        for scenario, expected in reference["verdicts"].items():
            actual = row["verdicts"].get(scenario)
            counts["scenario_errors"] += actual == "error"
            if expected in DECISIONS:
                counts["decisive"] += 1
                counts["matched"] += actual == expected
            else:
                counts["ambiguous"] += 1
                counts["unsupported"] += actual in DECISIONS
    return counts


def _metric(name, numerator, denominator, target=None, unit="%"):
    prefix = f"{name} {numerator}/{denominator} = "
    if denominator == 0:
        return prefix + "не определено"
    text = prefix + f"{100 * numerator / denominator:.2f}{unit}"
    if target is not None:
        text += " — цель достигнута" if 100 * numerator >= target * denominator else " — цель не достигнута"
    return text


def report(data):
    _mapping(data, "JSON", {"gold", "A", "B"})
    gold = _mapping(data["gold"], "gold")
    if not gold:
        raise ValueError("Добавьте хотя бы один полис в gold")
    for policy, reference in gold.items():
        _review(reference, f"gold.{policy}")
    gaps = sum(len(row["gaps"]) for row in gold.values())
    lines = [f"Полисов {len(gold)}"]
    found = {}
    for mode in ("A", "B"):
        c = _aggregate(gold, data[mode], mode)
        found[mode] = c["found"]
        lines.extend([
            f"\nРежим {mode}",
            f"Ошибок полисов {c['policy_errors']}. Ошибок сценариев {c['scenario_errors']}.",
            _metric("Точность исключений", c["correct"], c["extracted"], 85),
            _metric("Совпадение вердиктов", c["matched"], c["decisive"], 80),
            _metric("Полнота", c["found"], gaps),
            _metric("Ложные предупреждения", c["warnings"] - c["found"], c["warnings"]),
            _metric("Корректные ссылки", c["valid"], c["references"]),
            _metric("Необоснованные вердикты", c["unsupported"], c["ambiguous"]),
        ])
    # Знаменатель полноты одинаков в обоих режимах и сокращается в относительном приросте.
    delta = found["B"] - found["A"]
    lines += ["\nИзменение полноты от A к B",
              _metric("Относительный прирост", delta, found["A"], 30),
              _metric("Разница", delta, gaps, unit=" п.п.")]
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("review", type=Path, help="JSON с эталоном и проверенными ответами A и B")
    args = parser.parse_args()
    try:
        data = json.loads(args.review.read_text(encoding="utf-8-sig"), object_pairs_hook=_unique_keys)
        print(report(data))
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
