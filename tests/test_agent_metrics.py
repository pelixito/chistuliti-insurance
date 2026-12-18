import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from checks.agent_metrics import report


def sample():
    return {
        "gold": {
            "K1": {"exclusions": ["E1"], "gaps": ["G1", "G2"],
                   "verdicts": {"S1": "payout", "S2": "unknown"}},
            "K2": {"exclusions": ["E1"], "gaps": ["G1"],
                   "verdicts": {"S1": "denied", "S2": "payout"}},
        },
        "A": {
            "K1": {"exclusions": ["E1", "!F"], "gaps": ["G1", "!F"],
                   "verdicts": {"S1": "payout", "S2": "denied"}, "citations": {"a": True, "b": False}},
            "K2": {"error": "timeout"},
        },
        "B": {
            "K1": {"exclusions": ["E1"], "gaps": ["G1", "G2"],
                   "verdicts": {"S1": "unknown", "S2": "unknown"}, "citations": {"c": True}},
            "K2": {"exclusions": ["E1"], "gaps": [],
                   "verdicts": {"S1": "denied", "S2": "error"}, "citations": {}},
        },
    }


class AgentMetricsTests(unittest.TestCase):
    def test_exact_precision_and_agreement_targets(self):
        exclusions = [f"E{i}" for i in range(17)]
        scenarios = {f"S{i}": "payout" for i in range(5)}
        gold = {"exclusions": exclusions, "gaps": [], "verdicts": scenarios}
        result = {"exclusions": exclusions + ["!X", "!Y", "!Z"], "gaps": [],
                  "verdicts": {**scenarios, "S4": "error"}, "citations": {}}
        text = report({"gold": {"K": gold}, "A": {"K": result}, "B": {"K": result}})
        self.assertIn("Точность исключений 17/20 = 85.00% — цель достигнута", text)
        self.assertIn("Совпадение вердиктов 4/5 = 80.00% — цель достигнута", text)

    def test_micro_totals_preserve_errors_and_ambiguous_cases(self):
        result = report(sample())
        for line in [
            "Полисов 2", "Ошибок полисов 1", "Ошибок сценариев 1",
            "Точность исключений 1/2 = 50.00%", "Точность исключений 2/2 = 100.00%",
            "Полнота 1/3 = 33.33%", "Полнота 2/3 = 66.67%",
            "Ложные предупреждения 1/2 = 50.00%", "Корректные ссылки 1/2 = 50.00%",
            "Необоснованные вердикты 1/1", "Относительный прирост 1/1 = 100.00%",
            "Разница 1/3 = 33.33 п.п.",
        ]:
            self.assertIn(line, result)
        self.assertEqual(result.count("Совпадение вердиктов 1/3 = 33.33%"), 2)

    def test_zero_baseline_and_empty_denominators(self):
        data = sample()
        data["A"]["K1"] = {"error": "timeout"}
        result = report(data)
        self.assertIn("Относительный прирост 2/0 = не определено", result)
        self.assertIn("Разница 2/3 = 66.67 п.п.", result)
        self.assertIn("Точность исключений 0/0 = не определено", result)
        empty = {"exclusions": [], "gaps": [], "verdicts": {}}
        result = report({"gold": {"K": empty}, "A": {"K": {"error": "timeout"}},
                         "B": {"K": {**empty, "citations": {}}}})
        self.assertIn("Разница 0/0 = не определено", result)
        self.assertNotIn("цель достигнута", result)

    def test_negative_growth_and_inclusive_target(self):
        data = sample()
        data["A"], data["B"] = data["B"], data["A"]
        self.assertIn("Относительный прирост -1/2 = -50.00%", report(data))
        gaps = [str(n) for n in range(13)]
        data["gold"]["K1"]["gaps"] = gaps
        data["A"]["K1"]["gaps"] = gaps[:10]
        data["B"]["K1"]["gaps"] = gaps
        self.assertIn("Относительный прирост 3/10 = 30.00% — цель достигнута", report(data))

    def test_invalid_review_is_rejected(self):
        for mode, field, invalid in [
            ("gold", "gaps", ["G1", "G1"]), ("gold", "gaps", ["!X"]),
            ("A", "gaps", ["G1", "G1"]), ("A", "exclusions", ["!F", "!F"]),
            ("A", "exclusions", ["E99"]), ("B", "gaps", "G1"),
            ("A", "citations", {"a": 1}), ("B", "verdicts", {"S1": "payout"}),
            ("gold", "verdicts", {"S1": "error", "S2": "unknown"}),
            ("B", "verdicts", {"S1": "wrong", "S2": "unknown"}),
            ("A", "error", "timeout"),
        ]:
            with self.subTest(mode=mode, field=field, invalid=invalid):
                data = sample()
                data[mode]["K1"][field] = invalid
                with self.assertRaises(ValueError):
                    report(data)

    def test_cohorts_must_match(self):
        data = sample()
        del data["B"]["K2"]
        with self.assertRaises(ValueError):
            report(data)
        with self.assertRaises(ValueError):
            report({"gold": {}, "A": {}, "B": {}})

    def test_cli_rejects_repeated_json_keys_without_partial_results(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "review.json"
            for content, code in [(json.dumps(sample()), 0), ('{"gold": {}, "gold": {}}', 2)]:
                path.write_text(content, encoding="utf-8-sig")
                run = subprocess.run([sys.executable, "-X", "utf8", "-m", "checks.agent_metrics", str(path)],
                                     capture_output=True, encoding="utf-8")
                self.assertEqual(run.returncode, code, run.stderr)
                if code:
                    self.assertIn("Повтор", run.stderr)
                    self.assertEqual(run.stdout, "")
                else:
                    self.assertIn("Относительный прирост", run.stdout)
