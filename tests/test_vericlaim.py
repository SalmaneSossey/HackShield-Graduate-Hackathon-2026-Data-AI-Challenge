import json
import shutil
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from vericlaim.decision import audit_decision, decide
from vericlaim.evaluate import ORACLE
from vericlaim.evidence import DATA_ROOT, read_json
from vericlaim.ingest import POLICIES, ingest
from vericlaim.verification import run_check


class FixtureTests(unittest.TestCase):
    def test_public_oracle(self):
        for row in read_json(DATA_ROOT / ORACLE):
            claim_id = row["claim_id"]
            with self.subTest(claim_id=claim_id):
                store = ingest(claim_id)
                decision = decide(store)
                self.assertEqual(decision["decision"], row["coverage_decision"])
                self.assertEqual(decision["route"], row["route"])
                self.assertEqual(decision["fraud_risk"], row["fraud_risk"])
                self.assertTrue(set(row["required_citations"]).issubset(decision["clause_ids"]))
                audit = audit_decision(store, decision)
                self.assertEqual(audit["issues"], [])
                self.assertEqual(audit["citations_total"], audit["citations_resolved"])
                self.assertEqual(audit["findings_total"], audit["findings_supported"])

    def test_normal_calculation_and_sources(self):
        decision = decide(ingest("CLM-SYN-001"))
        self.assertEqual(decision["calculation"], {
            "repair_estimate_eur": 1850, "deductible_eur": 300, "eligible_amount_eur": 1550,
        })
        self.assertEqual(decision["sources"]["ev-policy-deductible"]["source_ref"],
                         "synthetic-dataset/policies.json#/0/deductible_eur")
        self.assertEqual(decision["sources"]["ev-pdf-estimate-amount"]["source_ref"],
                         "sample-claim/repair-estimate.txt#L5")
        self.assertTrue(decision["sources"]["C-05"]["source_ref"].endswith("#L19-L21"))
        self.assertIn("subtracted from the eligible repair amount", decision["sources"]["C-05"]["claim"])

    def test_standalone_form(self):
        store = ingest("CLM-DEMO-001")
        items = {item["evidence_id"]: item for item in store["evidences"]}
        self.assertEqual(items["ev-form-estimate-amount"]["attributes"]["amount_eur"], 1850)
        self.assertEqual(items["ev-form-estimate-amount"]["source_ref"],
                         "sample-claim/claim.json#/incident/estimated_amount_eur")
        self.assertEqual(items["ev-pdf-estimate-amount"]["attributes"]["amount_eur"], 1850)
        decision = decide(store)
        self.assertEqual((decision["decision"], decision["route"]), ("undetermined", "human_review"))
        self.assertEqual(decision["clause_ids"], ["C-01"])

    def test_policy_facts_drive_decision(self):
        with TemporaryDirectory() as directory:
            root = Path(directory) / "data"
            shutil.copytree(DATA_ROOT, root)
            path = root / POLICIES
            policies = read_json(path)
            policies[0]["deductible_eur"] = 400
            path.write_text(json.dumps(policies), encoding="utf-8")
            self.assertEqual(decide(ingest("CLM-SYN-001", root))["eligible_amount_eur"], 1450)
            policies[0]["effective_from"] = "2026-11-18"
            path.write_text(json.dumps(policies), encoding="utf-8")
            decision = decide(ingest("CLM-SYN-001", root))
            self.assertEqual((decision["decision"], decision["route"]), ("not_covered", "automatic"))
            self.assertEqual(decision["clause_ids"], ["C-01"])


class BehavioralTests(unittest.TestCase):
    def assert_check(self, check_id):
        result = run_check(check_id, DATA_ROOT)
        self.assertEqual(result["observed"], result["expected"])

    def test_estimate_source(self):
        self.assert_check("ESTIMATE_SOURCE")

    def test_form_key_order(self):
        self.assert_check("FORM_KEY_ORDER")

    def test_missing_estimate(self):
        self.assert_check("MISSING_ESTIMATE")

    def test_material_contradiction(self):
        self.assert_check("MATERIAL_CONTRADICTION")

    def test_missing_citation(self):
        self.assert_check("MISSING_CITATION")

    def test_wrong_clause(self):
        self.assert_check("WRONG_CLAUSE")

    def test_arbiter_store_only(self):
        self.assert_check("ARBITER_STORE_ONLY")

    def test_schema_failure(self):
        self.assert_check("SCHEMA_FAILURE")

    def test_malformed_estimate(self):
        self.assert_check("MALFORMED_ESTIMATE")

    def test_unreadable_estimate(self):
        self.assert_check("UNREADABLE_ESTIMATE")

    def test_wrong_clause_wording(self):
        self.assert_check("WRONG_CLAUSE_WORDING")

    def test_contradictory_incident_description(self):
        self.assert_check("CONTRADICTORY_INCIDENT_DESCRIPTION")

    def test_unsupported_policy_wording(self):
        self.assert_check("UNSUPPORTED_POLICY_WORDING")

    def test_unknown_mechanical_policy(self):
        self.assert_check("UNKNOWN_MECHANICAL_POLICY")
