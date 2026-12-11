"""Reproducible behavioral checks against isolated copies of the fixtures."""

import json
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch
import os

from .decision import CitationError, audit_decision, decide, validate_decision
from .evidence import EvidenceError, read_json
from .ingest import CLAIMS, DOCUMENT_ID, ingest
from .documents import ocr_available
from .policy import CONTRACT
from .synth import scanned_image, scanned_pdf, text_pdf

CONTROL = "CLM-SYN-001"
REPAIR = "sample-claim/repair-estimate.txt"


def _items(store):
    return {item["evidence_id"]: item for item in store["evidences"]}


def _store(root):
    return ingest(CONTROL, root)


def _update_form(root, update, claim_id=CONTROL):
    path = root / CLAIMS
    forms = read_json(path)
    index = next(index for index, form in enumerate(forms) if form["claim_id"] == claim_id)
    forms[index] = update(forms[index])
    path.write_text(json.dumps(forms), encoding="utf-8")


def _estimate_source(root):
    before = _store(root)
    path = root / REPAIR
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace("Montant total TTC: 1850 EUR", "Montant total TTC: 1950 EUR", 1), encoding="utf-8")
    after = _store(root)
    form = _items(after)["ev-form-estimate-amount"]
    repair = _items(after)["ev-pdf-estimate-amount"]
    old_repair = _items(before)["ev-pdf-estimate-amount"]
    expected, observed = {
        "form_amount_eur": 1850, "repair_amount_before_eur": 1850, "repair_amount_eur": 1950,
        "distinct_source_refs": True, "only_repair_amount_evidence_changed": True,
        "form_source": "synthetic-dataset/claims.json#/0/estimated_amount_eur",
        "repair_source": f"{REPAIR}#L5",
    }, {
        "form_amount_eur": form["attributes"]["amount_eur"],
        "repair_amount_before_eur": old_repair["attributes"]["amount_eur"],
        "repair_amount_eur": repair["attributes"]["amount_eur"],
        "distinct_source_refs": form["source_ref"] != repair["source_ref"],
        "form_source": form["source_ref"], "repair_source": repair["source_ref"],
    }
    before["evidences"] = [repair if item["evidence_id"] == repair["evidence_id"] else item
                           for item in before["evidences"]]
    observed["only_repair_amount_evidence_changed"] = before == after and old_repair != repair
    return expected, observed


def _form_key_order(root):
    before = decide(_store(root))
    _update_form(root, lambda form: dict(reversed(list(form.items()))))
    after = decide(_store(root))
    keys = ("decision", "route", "eligible_amount_eur", "fraud_score", "clause_ids", "citations")
    return {key: before[key] for key in keys}, {key: after[key] for key in keys}


def _document_review(root, status):
    store = _store(root)
    decision = decide(store)
    observed = {key: decision[key] for key in ("decision", "route", "fraud_risk", "fraud_score", "clause_ids")}
    observed["document_status"] = _items(store)[DOCUMENT_ID]["attributes"]["status"]
    return {
        "decision": "undetermined", "route": "human_review", "fraud_risk": "unknown",
        "fraud_score": None, "clause_ids": ["C-03"], "document_status": status,
    }, observed


def _missing_estimate(root):
    (root / REPAIR).unlink()
    return _document_review(root, "missing")


def _material_contradiction(root):
    before = decide(_store(root))

    def contradict(form):
        form["estimated_amount_eur"] = 9800
        form["incident"]["date"] = "2026-11-25"
        return form

    _update_form(root, contradict)
    after = decide(_store(root))
    return {
        "decision": "undetermined", "route": "fraud_review", "clause_ids": ["C-01", "C-04"],
        "risk_increased": True, "signals": ["material_amount_mismatch", "repair_predates_incident"],
        "values_explained": True,
    }, {
        "decision": after["decision"], "route": after["route"], "clause_ids": after["clause_ids"],
        "risk_increased": after["fraud_score"] > before["fraud_score"],
        "signals": [item["signal"] for item in after["fraud_signals"]],
        "values_explained": all(value in after["explanation"] for value in ("9,800", "1,850", "2026-11-18", "2026-11-25")),
    }


def _replace_citation(decision, old, new):
    decision["citations"] = [new if ref == old else ref for ref in decision["citations"]]
    for finding in decision["findings"]:
        finding["citations"] = [new if ref == old else ref for ref in finding["citations"]]


def _rejection(store, decision):
    try:
        validate_decision(store, decision)
    except CitationError as exc:
        return exc.code, exc.route
    return None, None


def _missing_citation(root):
    store = _store(root)
    decision = decide(store)
    invented = "ev-does-not-exist"
    _replace_citation(decision, "ev-form-incident-date", invented)
    audit = audit_decision(store, decision)
    error, route = _rejection(store, decision)
    return {"error": "citation_invalid", "route": "human_review", "unknown_id_reported": True}, {
        "error": error, "route": route,
        "unknown_id_reported": any(invented in issue for issue in audit["issues"]),
    }


def _wrong_clause(root):
    store = _store(root)
    decision = decide(store)
    _replace_citation(decision, "C-01", "C-02")
    decision["clause_ids"] = ["C-02", "C-05"]
    decision["sources"].pop("C-01")
    decision["sources"]["C-02"] = _items(store)["ev-contract-c-02"]
    audit = audit_decision(store, decision)
    error, route = _rejection(store, decision)
    return {
        "error": "citation_invalid", "route": "human_review",
        "all_ids_resolve": True, "collision_finding_rejected": True,
    }, {
        "error": error, "route": route, "all_ids_resolve": audit["citations_resolved"] == audit["citations_total"],
        "collision_finding_rejected": any("support finding covered_collision" in issue for issue in audit["issues"]),
    }


def _arbiter_store_only(root):
    store = _store(root)
    baseline = decide(store)
    serialized = json.dumps(store)
    root.rename(root.with_name("unavailable-inputs"))
    with patch("builtins.open", side_effect=AssertionError("Unexpected file access")), \
         patch("io.open", side_effect=AssertionError("Unexpected file access")):
        isolated = decide(json.loads(serialized))
    return {"raw_root_available": False, "same_decision": True, "eligible_amount_eur": 1550}, {
        "raw_root_available": root.exists(), "same_decision": isolated == baseline,
        "eligible_amount_eur": isolated["eligible_amount_eur"],
    }


def _schema_failure(root):
    store = _store(root)
    store["domain"] = "home"
    error, field_reported = None, False
    try:
        decide(store)
    except EvidenceError as exc:
        error, field_reported = exc.code, "$.domain" in str(exc)
    return {"error": "schema_failure", "field_reported": True}, {
        "error": error, "field_reported": field_reported,
    }


def _malformed_estimate(root):
    (root / REPAIR).write_text("Montant total TTC: unknown EUR\nDate du devis: 2026-11-18\n", encoding="utf-8")
    return _document_review(root, "malformed")


def _unreadable_estimate(root):
    (root / REPAIR).write_bytes(b"\xff\xfe\xff")
    return _document_review(root, "unreadable")


def _wrong_wording(root):
    store = _store(root)
    _items(store)["ev-contract-c-05"]["claim"] = "A deductible may be assessed separately."
    try:
        decide(store)
    except CitationError as exc:
        return {"error": "citation_invalid", "deductible_finding_rejected": True}, {
            "error": exc.code,
            "deductible_finding_rejected": any("wording for apply_deductible" in issue for issue in exc.audit["issues"]),
        }
    return {"error": "citation_invalid", "deductible_finding_rejected": True}, {
        "error": None, "deductible_finding_rejected": False,
    }


def _contradictory_description(root):
    description = "Engine failure without a collision."

    def change_description(form):
        form["incident"]["description"] = description
        return form

    _update_form(root, change_description)
    decision = decide(_store(root))
    both_fields = {"ev-form-incident-type", "ev-form-incident-description"}
    return {
        "decision": "undetermined", "route": "human_review", "eligible_amount_eur": None,
        "conflicting_fields_cited_together": True, "conflict_explained": True,
    }, {
        "decision": decision["decision"], "route": decision["route"],
        "eligible_amount_eur": decision["eligible_amount_eur"],
        "conflicting_fields_cited_together": any(both_fields.issubset(finding["citations"])
                                                 for finding in decision["findings"]),
        "conflict_explained": description in decision["explanation"],
    }


def _unsupported_policy_wording(root):
    path = root / CONTRACT
    original = path.read_text(encoding="utf-8")
    formatted = original.replace("Collision damage is covered when the incident occurs",
                                 "  COLLISION damage is covered\nwhen the incident occurs", 1)
    formatted = formatted.replace("reported damage", "**reported damage**", 1)
    path.write_text(formatted, encoding="utf-8")
    formatting_decision = decide(_store(root))

    updated = original.replace("\n## Clause C-02", "\nCollisions while parking are excluded.\n\n## Clause C-02", 1)
    path.write_text(updated, encoding="utf-8")
    observed = {"formatting_preserved_coverage": (
        formatting_decision["decision"], formatting_decision["route"], formatting_decision["eligible_amount_eur"]
    ) == ("covered", "automatic", 1550)}
    try:
        decision = decide(_store(root))
    except CitationError as exc:
        observed.update(error=exc.code, route=exc.route, accepted_decision=None,
                        rejected_clause_reported=any("wording" in issue and "C-01" in issue
                                                     for issue in exc.audit["issues"]))
    else:
        observed.update(error=None, route=decision["route"], accepted_decision=decision["decision"],
                        rejected_clause_reported=False)
    return {
        "error": "citation_invalid", "route": "human_review", "accepted_decision": None,
        "rejected_clause_reported": True, "formatting_preserved_coverage": True,
    }, observed


def _unknown_mechanical_policy(root):
    claim_id = "CLM-SYN-004"
    policy_id = "UNKNOWN-POLICY"
    _update_form(root, lambda form: {**form, "policy_id": policy_id}, claim_id=claim_id)
    decision = decide(ingest(claim_id, root))
    explanation = decision["explanation"]
    return {
        "decision": "undetermined", "route": "human_review", "missing_policy_explained": True,
        "policy_id_cited": True,
    }, {
        "decision": decision["decision"], "route": decision["route"],
        "missing_policy_explained": policy_id in explanation and "missing" in explanation,
        "policy_id_cited": "ev-form-policy-id" in decision["citations"],
    }


# ----------------------------------------------------------------------------- multimodal checks

LEFT_PHOTO = "../sample-claim/damage-left-side.svg"
FRONT_PHOTO = "../sample-claim/damage-front-bumper.svg"


def _summary(decision, *keys):
    return {key: decision[key] for key in keys}


def _set_attachments(root, attachments, description=None):
    def update(form):
        form["attachments"] = attachments
        if description:
            form["incident"]["description"] = description
        return form
    _update_form(root, update)


def _pdf_estimate(root, scanned):
    lines = (root / REPAIR).read_text(encoding="utf-8").splitlines()
    target = root / "sample-claim" / "repair-estimate.pdf"
    if scanned:
        scanned_pdf(lines, target)
    else:
        target.write_bytes(text_pdf(lines))
    _set_attachments(root, [LEFT_PHOTO, "../sample-claim/repair-estimate.pdf"])
    store = _store(root)
    decision = decide(store)
    items = _items(store)
    observed = _summary(decision, "decision", "route", "eligible_amount_eur")
    observed.update(extraction=items[DOCUMENT_ID]["attributes"].get("extraction"),
                    amount_source=items.get("ev-pdf-estimate-amount", {}).get("source_ref"),
                    document_status=items[DOCUMENT_ID]["attributes"]["status"])
    covered = {"decision": "covered", "route": "automatic", "eligible_amount_eur": 1550,
               "amount_source": "sample-claim/repair-estimate.pdf#p1-L5", "document_status": "ok"}
    if not scanned:
        return {**covered, "extraction": "pdf_text_layer"}, observed
    if ocr_available():
        return {**covered, "extraction": "ocr"}, observed
    return {"decision": "undetermined", "route": "human_review", "eligible_amount_eur": None,
            "extraction": None, "amount_source": None, "document_status": "ocr_unavailable"}, observed


def _pdf_text_estimate(root):
    return _pdf_estimate(root, scanned=False)


def _scanned_pdf_estimate(root):
    return _pdf_estimate(root, scanned=True)


def _photo_no_damage(root):
    _set_attachments(root, [FRONT_PHOTO, "../sample-claim/repair-estimate.txt"])
    decision = decide(_store(root))
    return {"decision": "undetermined", "route": "human_review", "eligible_amount_eur": None,
            "rule": "photo_damage_unconfirmed", "photo_cited": True}, {
        **_summary(decision, "decision", "route", "eligible_amount_eur"),
        "rule": decision["findings"][-1]["rule"],
        "photo_cited": "ev-image-damage-front-bumper" in decision["citations"],
    }


def _photo_location_conflict(root):
    _set_attachments(root, [LEFT_PHOTO, "../sample-claim/repair-estimate.txt"], "Rear impact while reversing.")
    decision = decide(_store(root))
    return {"decision": "undetermined", "route": "fraud_review", "fraud_risk": "high", "fraud_score": 0.7,
            "signals": ["photo_location_mismatch", "estimate_location_mismatch"], "clause_ids": ["C-01", "C-04"]}, {
        **_summary(decision, "decision", "route", "fraud_risk", "fraud_score", "clause_ids"),
        "signals": [item["signal"] for item in decision["fraud_signals"]],
    }


def _single_location_signal(root):
    _set_attachments(root, ["../sample-claim/repair-estimate.txt"], "Scrape on the right side.")
    decision = decide(_store(root))
    return {"decision": "undetermined", "route": "human_review", "fraud_risk": "medium", "fraud_score": 0.35,
            "signals": ["estimate_location_mismatch"]}, {
        **_summary(decision, "decision", "route", "fraud_risk", "fraud_score"),
        "signals": [item["signal"] for item in decision["fraud_signals"]],
    }


def _missing_photo(root):
    (root / "sample-claim" / "damage-left-side.svg").unlink()
    decision = decide(_store(root))
    return {"decision": "undetermined", "route": "human_review", "rule": "photo_evidence_review"}, {
        **_summary(decision, "decision", "route"), "rule": decision["findings"][-1]["rule"],
    }


def _raster_photo_review(root, name, write):
    write(root / "sample-claim" / name)
    _set_attachments(root, [f"../sample-claim/{name}", "../sample-claim/repair-estimate.txt"])
    store = _store(root)
    decision = decide(store)
    status = _items(store)[f"ev-image-{name.split('.')[0]}"]["attributes"]["status"]
    return decision, status


def _model_unavailable(root):
    with patch.dict(os.environ, {"VERICLAIM_DAMAGE_MODEL": str(root / "no-such-model.pt")}):
        decision, status = _raster_photo_review(root, "photo.png", lambda path: scanned_image(["car"]).save(path))
    return {"decision": "undetermined", "route": "human_review", "photo_status": "model_unavailable"}, {
        **_summary(decision, "decision", "route"), "photo_status": status,
    }


def _corrupt_photo(root):
    decision, status = _raster_photo_review(root, "photo.jpg", lambda path: path.write_bytes(b"\xff\xd8 not a jpeg"))
    return {"decision": "undetermined", "route": "human_review", "photo_rejected": True}, {
        **_summary(decision, "decision", "route"), "photo_rejected": status in ("unreadable", "model_unavailable"),
    }


def _with_statement(root, transcript, language="ara", description=None):
    """Decide CLM-SYN-001 with a transcribed statement added to its EvidenceStore."""
    from .audio import LANGUAGES, extract_facts
    from .evidence import evidence

    if description:
        _set_attachments(root, [LEFT_PHOTO, "../sample-claim/repair-estimate.txt"], description)
    store = _store(root)
    facts = extract_facts(transcript)
    store["evidences"].append(evidence(
        "ev-audio-statement", "audio", "sample-claim/statement.ogg", f"Statement: “{transcript}”", confidence=0.9,
        status="ok", language=language, language_label=LANGUAGES[language][0], transcript=transcript, **facts))
    return decide(store)


def _audio_agrees(root):
    decision = _with_statement(root, "واحد الطوموبيل ضربني من الجنب ليسر فالباركينغ")
    return {"decision": "covered", "route": "automatic", "statement_cited": True}, {
        **_summary(decision, "decision", "route"), "statement_cited": "ev-audio-statement" in decision["citations"]}


def _audio_denies_collision(root):
    decision = _with_statement(root, "Il n'y a eu aucune collision, c'est le moteur qui est tombé en panne.", "fra")
    return {"decision": "undetermined", "route": "human_review", "fraud_risk": "medium",
            "signals": ["statement_denies_collision"]}, {
        **_summary(decision, "decision", "route", "fraud_risk"),
        "signals": [item["signal"] for item in decision["fraud_signals"]]}


def _audio_location_conflict(root):
    decision = _with_statement(root, "ikkat yi tomobil zg dffir.", "shi", "Impact on the front left door.")
    return {"route": "human_review", "signals": ["statement_location_mismatch"]}, {
        "route": decision["route"], "signals": [item["signal"] for item in decision["fraud_signals"]]}


def _audio_missing(root):
    _set_attachments(root, [LEFT_PHOTO, "../sample-claim/repair-estimate.txt", "../sample-claim/statement.ogg"])
    decision = decide(_store(root))
    return {"decision": "undetermined", "route": "human_review", "rule": "statement_evidence_review"}, {
        **_summary(decision, "decision", "route"), "rule": decision["findings"][-1]["rule"]}


CHECKS = {
    "ESTIMATE_SOURCE": _estimate_source,
    "FORM_KEY_ORDER": _form_key_order,
    "MISSING_ESTIMATE": _missing_estimate,
    "MATERIAL_CONTRADICTION": _material_contradiction,
    "MISSING_CITATION": _missing_citation,
    "WRONG_CLAUSE": _wrong_clause,
    "ARBITER_STORE_ONLY": _arbiter_store_only,
    "SCHEMA_FAILURE": _schema_failure,
    "MALFORMED_ESTIMATE": _malformed_estimate,
    "UNREADABLE_ESTIMATE": _unreadable_estimate,
    "WRONG_CLAUSE_WORDING": _wrong_wording,
    "CONTRADICTORY_INCIDENT_DESCRIPTION": _contradictory_description,
    "UNSUPPORTED_POLICY_WORDING": _unsupported_policy_wording,
    "UNKNOWN_MECHANICAL_POLICY": _unknown_mechanical_policy,
    "PDF_TEXT_ESTIMATE": _pdf_text_estimate,
    "SCANNED_PDF_ESTIMATE": _scanned_pdf_estimate,
    "PHOTO_NO_DAMAGE": _photo_no_damage,
    "PHOTO_LOCATION_CONFLICT": _photo_location_conflict,
    "SINGLE_LOCATION_SIGNAL": _single_location_signal,
    "MISSING_PHOTO": _missing_photo,
    "MODEL_UNAVAILABLE": _model_unavailable,
    "CORRUPT_PHOTO": _corrupt_photo,
    "AUDIO_AGREES": _audio_agrees,
    "AUDIO_DENIES_COLLISION": _audio_denies_collision,
    "AUDIO_LOCATION_CONFLICT": _audio_location_conflict,
    "AUDIO_MISSING": _audio_missing,
}


def run_check(check_id, data_root):
    with TemporaryDirectory(prefix="vericlaim-check-") as directory:
        root = Path(directory) / "data"
        shutil.copytree(data_root, root)
        start = perf_counter()
        expected, observed = CHECKS[check_id](root)
        elapsed_ms = (perf_counter() - start) * 1000
    return {"id": check_id, "expected": expected, "observed": observed,
            "passed": expected == observed, "elapsed_ms": round(elapsed_ms, 3)}
