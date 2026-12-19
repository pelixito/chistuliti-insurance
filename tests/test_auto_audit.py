import unittest
from unittest.mock import patch

from policy_analysis.analysis import analyze, read_linked_rules
from policy_analysis.public_rules import dated_entry, exact_entry
from policy_analysis.agent.audit_topics import find_topics
from test_retrieval import policy_with_pages

HEADER = "Полис КАСКО\nСтраховщик: АО «АльфаСтрахование»\n"
REF = "Применяются Правила страхования средств наземного транспорта в редакции, действующей на дату заключения договора."
DATE = "Дата заключения договора: 29.05.2025"


class AutoAudit(unittest.TestCase):
    def test_only_confirmed_interval_matches(self):
        doc = policy_with_pages(HEADER + REF, DATE)
        entry = exact_entry(doc, "2025-05-29")
        self.assertEqual(dated_entry(doc), entry)
        self.assertEqual(dated_entry(policy_with_pages(HEADER + REF, DATE + ".")), entry)
        self.assertIsNone(dated_entry(policy_with_pages(HEADER + REF, DATE, REF.replace("наземного", "водного"))))
        for text in ("Срок действия с 29.05.2025", "Дата окончания: 29.05.2025",
                     DATE + "\nДата заключения договора: 30.05.2025", DATE.replace("29.", "28.")):
            self.assertIsNone(dated_entry(policy_with_pages(HEADER + REF, text)))
        self.assertIsNone(dated_entry(policy_with_pages(HEADER + "Страхование автомобиля.", DATE)))
        extended = entry.model_copy(update={"verified_through": "2025-06-30"})
        later = policy_with_pages(HEADER + REF, DATE.replace("29.05.", "01.06."))
        with patch("policy_analysis.public_rules.load_registry", return_value={"a": extended}):
            self.assertEqual(dated_entry(later), extended)
        with patch("policy_analysis.public_rules.load_registry", return_value={"a": extended, "b": extended}):
            self.assertIsNone(dated_entry(later))

    def test_registered_date_works_for_auto_and_rejects_foreign_attachment(self):
        doc = policy_with_pages(HEADER + REF, DATE)
        with patch("policy_analysis.analysis.registered_rules", return_value="verified") as get:
            self.assertEqual(read_linked_rules(doc, {}), "verified")
            get.assert_called_once_with(doc, "2025-05-29")
        with patch("policy_analysis.analysis.read_uploaded_policy", return_value=policy_with_pages("Чужие правила")):
            self.assertIsNone(read_linked_rules(doc, {"rules_document": {}}))

    def test_topic_hits_are_not_verdicts(self):
        doc = policy_with_pages(HEADER, "1. Франшиза 10000 рублей.", "2. Ремонт на СТО.")
        rules = policy_with_pages("4. Град и буря.", "5. Ремонт автомобиля.")
        topics = find_topics("kasko", doc, rules)
        self.assertGreaterEqual(len(topics), 12)
        self.assertIsNone(topics["Град и стихия"].get("policy"))
        self.assertEqual(topics["Град и стихия"]["rules"], 0)
        self.assertIn("policy", topics["Ремонт"])
        self.assertNotIn("Угон", find_topics("dms", doc, None))

    def test_unpaired_auto_report_keeps_direct_evidence_without_model(self):
        doc = policy_with_pages(HEADER + REF, "2. Не возмещаются повреждения при гонках.")
        with patch("policy_analysis.analysis.read_uploaded_policy", return_value=doc):
            card = analyze({"mode":"profile", "audit_view":True}, lambda: self.fail())
        self.assertEqual(card["audit_status"], "missing_rules")
        self.assertTrue(card["exclusions"])
        self.assertIn("дат", card["rules_notice"].lower())
        self.assertTrue(card["audit_topics"])
        self.assertFalse(any(row["label"] == "Пробел покрытия" for row in card["risks"]))

    def test_public_rule_cache_rechecks_hash_before_open(self):
        import hashlib
        import os
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from policy_analysis.public_rules import cached_rule_pdf
        data = b"rule contents"
        digest = hashlib.sha256(data).hexdigest()
        doc = policy_with_pages(HEADER + REF, DATE)
        entry = exact_entry(doc, "2025-05-29").model_copy(update={"sha256":digest})
        with TemporaryDirectory() as root, patch.dict(os.environ, {"INSURANCE_DOCUMENTS_ROOT":root}), patch(
                "policy_analysis.public_rules.load_registry", return_value={"rule":entry}):
            target = Path(root, *entry.source.split("/")[-2:])
            target.parent.mkdir()
            target.write_bytes(data)
            self.assertEqual(cached_rule_pdf(digest), data)
            target.write_bytes(b"changed")
            self.assertIsNone(cached_rule_pdf(digest))
            self.assertIsNone(cached_rule_pdf("../outside"))

    def test_topic_evidence_reaches_model_and_reviewer(self):
        from policy_analysis.profile import profile
        from test_agent_audit import Recorder
        policy = policy_with_pages(HEADER, "1. Ремонт на СТО.")
        rules = policy_with_pages("1. Условия страхования.", "2. Ремонт после происшествия.")
        draft = {"risks":[{"label":"Осмотр и ремонт","value":"Ремонт на СТО.",
                           "citations":[{"index":1,"quote":"Ремонт на СТО."}]}]}
        model = Recorder(draft)
        with patch("policy_analysis.profile.ranked_rule_fragments",return_value={}), patch(
                "policy_analysis.profile._ranked_fragments",side_effect=[{},{}]):
            result = profile(policy,rules,model)
        self.assertIn(rules.clause_fragments[1].text, [p["text"] for p in model.requests[0]["passages"]])
        self.assertIn(rules.clause_fragments[1].text, [p["text"] for p in model.requests[1]["evidence"]])
        self.assertEqual(result["status"],"ok")
