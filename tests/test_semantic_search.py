import json
import tempfile
import unittest
from pathlib import Path

from policy_analysis.agent_bridge import run_k3
from policy_analysis.citations import attach_citations
from policy_analysis.retrieval import prepare_agent_input
from policy_analysis.rule_index import build_index, semantic_search
from policy_analysis.semantic_features import embed

PILOT = Path(__file__).resolve().parents[1] / "examples" / "pilot"


class SemanticSearchTests(unittest.TestCase):
    def test_paraphrase_matches_even_without_shared_words(self):
        query = embed("машину украли")
        relevant = embed("Угон автомобиля включён в покрытие.")
        unrelated = embed("Полис действует в течение года.")
        similar = embed("Хищение, утрата или повреждение регистрационных знаков ТС.")

        def similarity(vector):
            return sum(a * b for a, b in zip(query, vector))

        self.assertGreater(similarity(relevant), similarity(unrelated) + 0.3)
        self.assertGreater(similarity(relevant), similarity(similar))

    def test_chroma_persists_source_and_filters_registry_id(self):
        try:
            import chromadb
        except ImportError:
            self.skipTest("Установите chistuliti-insurance[search].")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            catalog = json.loads((PILOT / "registry.json").read_text(encoding="utf-8"))
            for name, entry in catalog.items():
                entry["source"] = str(PILOT / entry["source"])
                entry["source_url"] = f"https://example.org/{name}.pdf"
            registry = root / "registry.json"
            registry.write_text(json.dumps(catalog), encoding="utf-8")
            first = build_index(registry, root / "db")
            self.assertEqual(first, build_index(registry, root / "db"))
            results = semantic_search(
                root / "db", "машину украли", registry_ids=["kasko-rules-v1"], limit=1
            )
            self.assertEqual(len(results), 1)
            item = results[0]
            self.assertEqual(item["source"]["source_url"], "https://example.org/kasko-rules-v1.pdf")
            self.assertEqual(item["source"]["page"], 12)
            self.assertEqual(item["source"]["clause_number"], "12.1")
            self.assertIn("Угон не покрывается", item["text"])
            data = prepare_agent_input(
                registry, "kasko-policy", "theft", "Ключи не переданы.", index_dir=root / "db"
            )
            self.assertEqual([clause["kind"] for clause in data["clauses"]], ["coverage", "exclusion"])
            self.assertNotIn("kasko-no-rules", {c["source"]["registry_id"] for c in data["clauses"]})

    def test_verdict_can_show_policy_continuation_and_rule(self):
        data = prepare_agent_input(PILOT / "registry.json", "kasko-policy", "theft", "Ключи не переданы.")
        rule = data["clauses"][1]
        verdict = {
            "status": "decided",
            "verdict": {"outcome": "denied", "source": rule["source"], "quote": rule["quote"]},
        }
        output = attach_citations(data, verdict)
        self.assertEqual([c["source"]["page"] for c in output["verdict"]["citations"]], [12, 1, 2])
        self.assertEqual([c["role"] for c in output["verdict"]["citations"]],
                         ["basis", "context", "continuation"])
        with self.assertRaises(ValueError):
            attach_citations(data, {"status": "decided", "verdict": {**verdict["verdict"], "quote": "подмена"}})

    def test_bridge_passes_k3_fields_and_preserves_result(self):
        data = prepare_agent_input(PILOT / "registry.json", "kasko-policy", "theft", "Ключи не переданы.")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "agent_cli.py").write_text(
                """import json
import sys
from pathlib import Path

data = json.loads(Path(sys.argv[1]).read_text(encoding='utf-8'))
assert set(data) == {'event_id', 'facts', 'clauses'}
assert data['event_id'] == 'theft' and data['facts']
coverage, rule = data['clauses']
assert coverage['source']['clause_number'] is None
assert rule['source']['page'] == 12
result = {key: rule[key] for key in ('quote', 'source', 'limit_rub', 'deductible_rub')}
result.update(outcome='denied', reason='demo')
print(json.dumps({'status': 'decided', 'verdict': result, 'message': None}))
""",
                encoding="utf-8",
            )
            legacy = run_k3(data, root)
            package = root / "policy_analysis"
            cli = package / "cli"
            cli.mkdir(parents=True)
            (package / "__init__.py").touch()
            (cli / "__init__.py").touch()
            (root / "agent_cli.py").rename(cli / "agent_cli.py")
            current = run_k3(data, root)
        self.assertEqual(current, legacy)
        verdict = current["verdict"]
        self.assertEqual(verdict["outcome"], "denied")
        self.assertEqual(verdict["reason"], "demo")
        self.assertEqual([citation["source"]["page"] for citation in verdict["citations"]], [12, 1, 2])

    def test_bridge_returns_missing_edition_without_launching_agent(self):
        data = prepare_agent_input(PILOT / "registry.json", "kasko-no-rules", "theft", "Ключи не переданы.")
        output = run_k3(data, PILOT)
        self.assertEqual(output["status"], "insufficient_evidence")
        self.assertIsNone(output["verdict"])
        self.assertIn("kasko-rules-missing", output["message"])
