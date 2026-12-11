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

    def test_pdf_text_estimate(self):
        self.assert_check("PDF_TEXT_ESTIMATE")

    def test_scanned_pdf_estimate(self):
        self.assert_check("SCANNED_PDF_ESTIMATE")

    def test_photo_no_damage(self):
        self.assert_check("PHOTO_NO_DAMAGE")

    def test_photo_location_conflict(self):
        self.assert_check("PHOTO_LOCATION_CONFLICT")

    def test_single_location_signal(self):
        self.assert_check("SINGLE_LOCATION_SIGNAL")

    def test_missing_photo(self):
        self.assert_check("MISSING_PHOTO")

    def test_model_unavailable(self):
        self.assert_check("MODEL_UNAVAILABLE")

    def test_corrupt_photo(self):
        self.assert_check("CORRUPT_PHOTO")


class ReaderTests(unittest.TestCase):
    def test_amount_formats(self):
        from vericlaim.documents import parse_amount
        for text, expected in (("1850 EUR", 1850), ("1 850,00 €", 1850), ("€1,850.00", 1850),
                               ("1.850,49 EUR", 1850), ("1850,50", 1851), ("unknown EUR", None)):
            with self.subTest(text=text):
                self.assertEqual(parse_amount(text), expected)

    def test_date_formats(self):
        from vericlaim.documents import parse_date
        self.assertEqual(parse_date("2026-11-18"), "2026-11-18")
        self.assertEqual(parse_date("18/11/2026"), "2026-11-18")
        self.assertEqual(parse_date("31/02/2026"), None)

    def test_tax_inclusive_total_wins(self):
        from vericlaim.documents import extract_fields
        lines = [("x#L1", "Total HT: 1 541,67 EUR", 1.0), ("x#L2", "Total TTC: 1 850,00 EUR", 1.0)]
        self.assertEqual(extract_fields(lines)["amount"]["value"], 1850)
        self.assertEqual(extract_fields(lines)["amount"]["ref"], "x#L2")

    def test_zones(self):
        from vericlaim.zones import compatible, zones_in
        self.assertEqual(zones_in("aile avant gauche et portière avant gauche"), ["front", "left", "side"])
        self.assertEqual(zones_in("Engine failure without a collision."), [])
        self.assertTrue(compatible(["side"], ["front", "left", "side"]))
        self.assertFalse(compatible(["rear"], ["front", "left", "side"]))
        self.assertFalse(compatible(["left", "side"], ["right", "side"]))


class ReviewScreenTests(unittest.TestCase):
    def test_review_pages(self):
        from vericlaim.review import build
        with TemporaryDirectory() as directory:
            out = Path(directory)
            results = dict(build(out, DATA_ROOT))
            self.assertEqual(results["CLM-SYN-003"]["route"], "fraud_review")
            page = (out / "CLM-SYN-003.html").read_text(encoding="utf-8")
            self.assertIn("material_amount_mismatch", page)
            self.assertIn('id="ev-pdf-estimate-amount"', page)
            self.assertIn("Save review as JSON", page)
            self.assertNotIn("Save review as JSON", (out / "CLM-SYN-001.html").read_text(encoding="utf-8"))
            self.assertTrue((out / "index.html").is_file())


class AudioTests(unittest.TestCase):
    def test_statement_facts(self):
        from vericlaim.audio import extract_facts
        french = extract_facts("Une voiture m'a percuté à l'arrière gauche le 17 novembre 2026.")
        self.assertEqual((french["zones"], french["mentions_collision"], french["statement_date"]),
                         (["left", "rear", "side"], True, "2026-11-17"))
        darija = extract_facts("واحد الطوموبيل ضربني من اللور")
        self.assertEqual((darija["zones"], darija["mentions_collision"]), (["rear"], True))
        denial = extract_facts("ماكانش شي اصطدام، غير الموطور تخسر")
        self.assertTrue(denial["denies_collision"] and denial["mentions_mechanical"])
        english = extract_facts("I was hit on the front right door on November 3, 2026.")
        self.assertEqual((english["zones"], english["statement_date"]), (["front", "right", "side"], "2026-11-03"))
        amazigh = extract_facts("ikkat yi tomobil g tawwurt n zelmad")
        self.assertEqual(amazigh["zones"], ["left", "side"])

    def test_audio_checks(self):
        for check_id in ("AUDIO_AGREES", "AUDIO_DENIES_COLLISION", "AUDIO_LOCATION_CONFLICT", "AUDIO_MISSING"):
            with self.subTest(check_id=check_id):
                result = run_check(check_id, DATA_ROOT)
                self.assertEqual(result["observed"], result["expected"])


class WordingTests(unittest.TestCase):
    def test_no_collision_wording(self):
        from vericlaim.decision import NO_COLLISION
        from vericlaim.zones import _plain
        for text, expected in (("Panne de boîte de vitesses, sans aucune collision.", True),
                               ("Engine failure without a collision.", True), ("Il n'y a pas eu d'accident.", True),
                               ("Gearbox failure, no collision involved.", True),
                               ("Front-end collision at a roundabout.", False), ("Lateral impact while parking.", False)):
            with self.subTest(text=text):
                self.assertEqual(bool(NO_COLLISION.search(_plain(text))), expected)

    def test_photo_annotation_wording(self):
        from vericlaim.vision import DAMAGE, NO_DAMAGE
        self.assertTrue(DAMAGE.search("rear view, damaged bumper, cracked and pushed in"))
        self.assertTrue(DAMAGE.search("portiere rayee et cabossee"))
        self.assertTrue(NO_DAMAGE.search("clean front view, no damage visible"))
        self.assertTrue(NO_DAMAGE.search("vehicule vu de face avec un pare-chocs intact"))


class OutputTests(unittest.TestCase):
    def test_letter_and_retrieval(self):
        from vericlaim.outputs import build_outputs, faithful
        store = ingest("CLM-SYN-001")
        decision = decide(store)
        out = build_outputs(decision, store)
        letter = out["letter"]["text"]
        for fact in ("CLM-SYN-001", "C-01", "C-05", "1 850 €", "300 €", "1 550 €"):
            self.assertIn(fact, letter)
        top = [row["clause_id"] for row in out["clause_retrieval"] if row["top_k"]]
        self.assertTrue({"C-01", "C-05"} <= set(top))
        self.assertTrue(faithful(letter, decision, letter))
        self.assertFalse(faithful(letter.replace("1 550 €", "1 950 €"), decision, letter))
        self.assertFalse(faithful(letter + " Vous recevrez aussi 200 €.", decision, letter))

    def test_review_letter_lists_missing_evidence(self):
        from vericlaim.outputs import draft_letter
        store = ingest("CLM-SYN-002")
        letter = draft_letter(decide(store), store)
        self.assertIn("gestionnaire", letter)
        self.assertIn("No repair document is listed", letter)
