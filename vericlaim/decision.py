"""Coverage rules and citation audit over the EvidenceStore alone."""

import re

from .evidence import EvidenceError, VeriClaimError, valid_amount, valid_date, validate_store
from .policy import clause_index, supports_clause
from .zones import _plain, compatible, valid_zones

FORM_TYPE = "ev-form-incident-type"
FORM_DESCRIPTION = "ev-form-incident-description"
FORM_DATE = "ev-form-incident-date"
FORM_AMOUNT = "ev-form-estimate-amount"
DOCUMENT = "ev-pdf-estimate-document"
REPAIR_AMOUNT = "ev-pdf-estimate-amount"
REPAIR_DATE = "ev-pdf-estimate-date"
POLICY_ID = "ev-form-policy-id"
COVERAGE = "ev-policy-coverage"
START = "ev-policy-effective-from"
END = "ev-policy-effective-to"
DEDUCTIBLE = "ev-policy-deductible"
REPAIR_ZONE = "ev-pdf-estimate-zone"
FRAUD_THRESHOLD = 0.70
SIGNAL_WEIGHT = 0.70
# Each fraud signal carries a fixed, documented weight; the score is their capped sum.
# Hard contradictions (amount, chronology) reach the review threshold alone, as clause C-04
# requires. Location mismatches rely on coarse keyword zones, so each counts half and two
# independent ones are needed to reach the threshold.
SIGNAL_WEIGHTS = {
    "material_amount_mismatch": SIGNAL_WEIGHT,
    "repair_predates_incident": SIGNAL_WEIGHT,
    "photo_location_mismatch": 0.35,
    "estimate_location_mismatch": 0.35,
    "photo_estimate_location_mismatch": 0.35,
    "statement_denies_collision": 0.35,
    "statement_location_mismatch": 0.35,
    "statement_date_mismatch": 0.35,
}
MEDIUM_RISK = 0.30
MATERIAL_AMOUNT_EUR = 500
MATERIAL_AMOUNT_PERCENT = 25
# A description that rules out a collision, in English or French (accents removed before matching).
NO_COLLISION = re.compile(r"\b(?:(?:without (?:an? |any )?|no |not an? )(?:collision|crash|impact)"
                          r"|(?:sans (?:aucune? |de |d'|la moindre )?|aucune? |pas (?:eu )?(?:de |d'))(?:collision|choc|accident|accrochage))\b",
                          re.IGNORECASE)


class CitationError(VeriClaimError):
    code = "citation_invalid"
    route = "human_review"

    def __init__(self, audit):
        self.audit = audit
        super().__init__("; ".join(audit["issues"]))


def _finding(rule, text, *citations):
    return {"rule": rule, "text": text, "citations": list(citations)}


def _facts(store):
    return {item["evidence_id"]: item for item in store["evidences"]}


def _value(facts, evidence_id, key, value_type):
    item = facts.get(evidence_id)
    if item is None:
        raise EvidenceError(f"Required evidence record is absent: {evidence_id}")
    origin = evidence_id.split("-")[1]
    expected_type = "contract" if origin == "policy" else origin
    if item["source_type"] != expected_type or not item.get("source_ref"):
        raise EvidenceError(f"Missing or incompatible source for {evidence_id}")
    attributes = item.get("attributes", {})
    if attributes.get("status") != "ok":
        return None
    value = attributes.get(key)
    if type(value) is not value_type:
        raise EvidenceError(f"Invalid {key} in {evidence_id}")
    if (key == "amount_eur" and not valid_amount(value)
            or key.endswith("date") and not valid_date(value)
            or key == "coverage" and any(not isinstance(item, str) for item in value)):
        raise EvidenceError(f"Invalid {key} in {evidence_id}")
    return value


def _fraud_findings(form_amount, repair_amount, incident_date, repair_date):
    findings = []
    difference = abs(form_amount - repair_amount)
    if difference >= MATERIAL_AMOUNT_EUR and difference * 100 >= repair_amount * MATERIAL_AMOUNT_PERCENT:
        findings.append(_finding(
            "material_amount_mismatch",
            f"The form declares €{form_amount:,}, while the repair document lists €{repair_amount:,}, a difference of €{difference:,}.",
            FORM_AMOUNT, REPAIR_AMOUNT, "C-04",
        ))
    if repair_date < incident_date:
        findings.append(_finding(
            "repair_predates_incident",
            f"The repair document dated {repair_date} predates the reported incident on {incident_date}.",
            FORM_DATE, REPAIR_DATE, "C-04",
        ))
    return findings


def _photos(facts):
    """Validated photo records: (evidence_id, status, damage_detected, damage_zones)."""
    photos = []
    for evidence_id, item in facts.items():
        if not evidence_id.startswith("ev-image-"):
            continue
        if item["source_type"] != "image" or not item.get("source_ref"):
            raise EvidenceError(f"Missing or incompatible source for {evidence_id}")
        attributes = item.get("attributes", {})
        status = attributes.get("status")
        damaged = attributes.get("damage_detected")
        zones = attributes.get("damage_zones", [])
        if status == "ok" and (type(damaged) is not bool or not valid_zones(zones)):
            raise EvidenceError(f"Invalid photo attributes in {evidence_id}")
        photos.append((evidence_id, status, damaged, zones if status == "ok" else []))
    return photos


def _zones(facts, evidence_id):
    item = facts.get(evidence_id)
    if not item or item.get("attributes", {}).get("status") != "ok":
        return []
    zones = item["attributes"].get("zones", [])
    if not valid_zones(zones):
        raise EvidenceError(f"Invalid zones in {evidence_id}")
    return zones


def _photo_findings(facts):
    """Photo checks: unusable photos or photos without visible damage need a reviewer (C-03)."""
    photos = _photos(facts)
    if not photos:
        return []
    unusable = [evidence_id for evidence_id, status, _, _ in photos if status != "ok"]
    if unusable:
        details = " ".join(facts[evidence_id]["claim"] for evidence_id in unusable)
        return [_finding("photo_evidence_review",
                         f"Photo evidence could not be analysed, so the damage is unconfirmed. {details}",
                         *unusable, "C-03")]
    if not any(damaged for _, _, damaged, _ in photos):
        ids = [evidence_id for evidence_id, _, _, _ in photos]
        return [_finding("photo_damage_unconfirmed",
                         "No supplied photo shows the declared damage. Absence in a photo does not prove fraud; "
                         "a reviewer must confirm the damage.",
                         FORM_DESCRIPTION, *ids, "C-01", "C-03")]
    return []


def _location_findings(facts):
    """Compare the damage location named by the form, the repair estimate and the photos."""
    form_zones = _zones(facts, FORM_DESCRIPTION)
    repair_zones = _zones(facts, REPAIR_ZONE)
    damaged = [(evidence_id, zones) for evidence_id, status, damaged, zones in _photos(facts)
               if status == "ok" and damaged and zones]
    findings = []
    description = facts[FORM_DESCRIPTION]["attributes"].get("description") if form_zones else None
    for evidence_id, zones in damaged:
        if form_zones and not compatible(form_zones, zones):
            findings.append(_finding(
                "photo_location_mismatch",
                f"The form describes “{description}” ({', '.join(form_zones)}), but {evidence_id} shows damage at "
                f"{', '.join(zones)}.",
                FORM_DESCRIPTION, evidence_id, "C-01", "C-04"))
            break
    if form_zones and repair_zones and not compatible(form_zones, repair_zones):
        findings.append(_finding(
            "estimate_location_mismatch",
            f"The form describes “{description}” ({', '.join(form_zones)}), but the repair estimate covers "
            f"{', '.join(repair_zones)}.",
            FORM_DESCRIPTION, REPAIR_ZONE, "C-01", "C-04"))
    if repair_zones:
        for evidence_id, zones in damaged:
            if not compatible(repair_zones, zones):
                findings.append(_finding(
                    "photo_estimate_location_mismatch",
                    f"The repair estimate covers {', '.join(repair_zones)}, but {evidence_id} shows damage at "
                    f"{', '.join(zones)}.",
                    REPAIR_ZONE, evidence_id, "C-01", "C-04"))
                break
    return findings


def _statements(facts):
    """Validated recorded statements: (evidence_id, status, attributes)."""
    statements = []
    for evidence_id, item in facts.items():
        if not evidence_id.startswith("ev-audio-"):
            continue
        if item["source_type"] != "audio" or not item.get("source_ref"):
            raise EvidenceError(f"Missing or incompatible source for {evidence_id}")
        attributes = item.get("attributes", {})
        if attributes.get("status") == "ok" and (not valid_zones(attributes.get("zones", []))
                                                 or type(attributes.get("denies_collision")) is not bool):
            raise EvidenceError(f"Invalid statement attributes in {evidence_id}")
        statements.append((evidence_id, attributes.get("status"), attributes))
    return statements


def _statement_findings(facts):
    """Compare each transcribed statement with the form: collision, location and date."""
    findings = []
    form_zones = _zones(facts, FORM_DESCRIPTION)
    form_date = facts.get(FORM_DATE, {}).get("attributes", {}).get("incident_date")
    for evidence_id, status, attributes in _statements(facts):
        if status != "ok":
            continue
        language = attributes.get("language_label", "the recorded language")
        if attributes["denies_collision"]:
            findings.append(_finding(
                "statement_denies_collision",
                f"The form declares a collision, but the recorded statement ({language}) denies any collision.",
                FORM_TYPE, evidence_id, "C-01", "C-04"))
        zones = attributes.get("zones", [])
        if form_zones and zones and not compatible(form_zones, zones):
            findings.append(_finding(
                "statement_location_mismatch",
                f"The form places the damage at {', '.join(form_zones)}, but the recorded statement ({language}) "
                f"places it at {', '.join(zones)}.",
                FORM_DESCRIPTION, evidence_id, "C-01", "C-04"))
        spoken = attributes.get("statement_date")
        if form_date and spoken and spoken != form_date:
            findings.append(_finding(
                "statement_date_mismatch",
                f"The form dates the incident {form_date}, but the recorded statement says {spoken}.",
                FORM_DATE, evidence_id, "C-04"))
    return findings


def _statement_review(facts):
    unusable = [evidence_id for evidence_id, status, _ in _statements(facts) if status != "ok"]
    if not unusable:
        return []
    details = " ".join(facts[evidence_id]["claim"] for evidence_id in unusable)
    return [_finding("statement_evidence_review",
                     f"A recorded statement could not be used, so a reviewer must listen to it. {details}",
                     *unusable, "C-03")]


def _signals(findings):
    return [{"signal": finding["rule"], "weight": SIGNAL_WEIGHTS[finding["rule"]], "citations": finding["citations"]}
            for finding in findings if finding["rule"] in SIGNAL_WEIGHTS]


def _mechanical_exclusion(facts, description):
    policy_id = _value(facts, POLICY_ID, "policy_id", str)
    coverage = _value(facts, COVERAGE, "coverage", list)
    start = _value(facts, START, "date", str)
    end = _value(facts, END, "date", str)
    if any(value is None for value in (policy_id, coverage, start, end)):
        policy = f"Policy {policy_id}" if policy_id else "The declared policy"
        return "undetermined", "human_review", None, [_finding(
            "mechanical_policy_review",
            f"{policy} is missing or incomplete in the supplied records. "
            "Verify the policy before applying the mechanical exclusion.",
            POLICY_ID, COVERAGE, START, END, "C-02",
        )], None

    incident_date = _value(facts, FORM_DATE, "incident_date", str)
    if incident_date is None or not start <= incident_date <= end:
        return "undetermined", "human_review", None, [_finding(
            "mechanical_policy_period_review",
            "The dates do not establish that the policy was in force for this incident. "
            "Verify the policy period before applying the mechanical exclusion.",
            FORM_DATE, POLICY_ID, START, END, "C-02",
        )], None

    return "not_covered", "automatic", None, [_finding(
        "mechanical_exclusion",
        f"Policy {policy_id} was in force on {incident_date}. "
        f"The form reports mechanical failure without a collision. The description says “{description}”",
        FORM_TYPE, FORM_DESCRIPTION, FORM_DATE, POLICY_ID, COVERAGE, START, END, "C-02",
    )], []


def _derive(facts):
    incident_type = _value(facts, FORM_TYPE, "incident_type", str)
    description = _value(facts, FORM_DESCRIPTION, "description", str)
    if description and NO_COLLISION.search(_plain(description)):
        if incident_type == "collision":
            return "undetermined", "human_review", None, [_finding(
                "incident_description_conflict",
                f"The form classifies the incident as a collision. The description says “{description}” "
                "Resolve the conflict before deciding coverage.",
                FORM_TYPE, FORM_DESCRIPTION, "C-01",
            )], None
        if incident_type == "mechanical_failure":
            return _mechanical_exclusion(facts, description)

    if incident_type != "collision":
        return "undetermined", "human_review", None, [_finding(
            "incident_type_review", "A reviewer needs to verify the form's incident description and classification.",
            FORM_TYPE, FORM_DESCRIPTION, "C-03",
        )], None

    incident_date = _value(facts, FORM_DATE, "incident_date", str)
    form_amount = _value(facts, FORM_AMOUNT, "amount_eur", int)
    if DOCUMENT not in facts:
        raise EvidenceError(f"Required evidence record is absent: {DOCUMENT}")
    document = facts[DOCUMENT]
    repair_ready = document.get("attributes", {}).get("status") == "ok"
    repair_amount = _value(facts, REPAIR_AMOUNT, "amount_eur", int) if repair_ready else None
    repair_date = _value(facts, REPAIR_DATE, "estimate_date", str) if repair_ready else None

    missing = [key for key, value in ((FORM_DATE, incident_date), (FORM_DESCRIPTION, description),
                                     (FORM_AMOUNT, form_amount)) if value is None]
    if not repair_ready:
        missing.append(DOCUMENT)
    else:
        missing.extend(key for key, value in ((REPAIR_AMOUNT, repair_amount), (REPAIR_DATE, repair_date)) if value is None)
    if missing:
        details = " ".join(facts[key]["claim"] for key in missing)
        return "undetermined", "human_review", None, [_finding(
            "evidence_review", f"Coverage and fraud risk require review. {details}", *missing, "C-03",
        ), *_photo_findings(facts)], None

    contradictions = [*_fraud_findings(form_amount, repair_amount, incident_date, repair_date),
                      *_location_findings(facts), *_statement_findings(facts)]
    signals = _signals(contradictions)
    score = sum(signal["weight"] for signal in signals)
    if score >= FRAUD_THRESHOLD:
        context = _finding(
            "collision_consistency_required",
            "Collision coverage remains undetermined until a reviewer resolves the contradictions. The signals justify review and cannot establish fraud.",
            FORM_TYPE, "C-01", "C-04",
        )
        return "undetermined", "fraud_review", None, [context, *contradictions], signals

    photo_findings = [*_photo_findings(facts), *_statement_review(facts)]
    if photo_findings or signals:
        context = []
        if signals:
            context = [_finding(
                "fraud_signal_review",
                f"Fraud signals score {score:.2f}, below the {FRAUD_THRESHOLD:.2f} fraud-review threshold. "
                "A reviewer should resolve them before coverage is decided.",
                FORM_TYPE, "C-01", "C-04",
            )]
        return "undetermined", "human_review", None, [*context, *contradictions, *photo_findings], signals

    policy_id = _value(facts, POLICY_ID, "policy_id", str)
    coverage = _value(facts, COVERAGE, "coverage", list)
    start = _value(facts, START, "date", str)
    end = _value(facts, END, "date", str)
    deductible = _value(facts, DEDUCTIBLE, "amount_eur", int)
    unverified = [key for key, value in ((POLICY_ID, policy_id), (COVERAGE, coverage), (START, start),
                                       (END, end), (DEDUCTIBLE, deductible)) if value is None]
    if unverified or start > end:
        return "undetermined", "human_review", None, [_finding(
            "policy_review", "The supplied policy details are incomplete or inconsistent. Verify the policy before deciding coverage.",
            FORM_TYPE, *(unverified or [START, END]), "C-01",
        )], []

    if not start <= incident_date <= end or "collision_damage" not in coverage:
        return "not_covered", "automatic", None, [_finding(
            "collision_policy_ineligible",
            f"The collision on {incident_date} lacks an active collision guarantee. Policy dates are {start} through {end} and listed coverage is {', '.join(coverage) or 'empty'}.",
            FORM_TYPE, FORM_DATE, POLICY_ID, COVERAGE, START, END, "C-01",
        )], []

    eligible = max(0, repair_amount - deductible)
    calculation = {"repair_estimate_eur": repair_amount, "deductible_eur": deductible, "eligible_amount_eur": eligible}
    confirming = [evidence_id for evidence_id, _, damaged, _ in _photos(facts) if damaged]
    photo_text = (f" {len(confirming)} photo(s) show damage consistent with the declaration."
                  if confirming else " No photo was supplied; the repair document is the damage evidence.")
    location = [REPAIR_ZONE] if REPAIR_ZONE in facts and _zones(facts, REPAIR_ZONE) else []
    statements = [evidence_id for evidence_id, status, _ in _statements(facts) if status == "ok"]
    if statements:
        photo_text += f" {len(statements)} recorded statement(s) agree with the declaration."
    coverage_finding = _finding(
        "covered_collision",
        f"The declared collision on {incident_date} falls within the {start} to {end} collision guarantee. "
        f"The form and repair evidence pass the amount, chronology and location checks.{photo_text}",
        FORM_TYPE, FORM_DESCRIPTION, FORM_DATE, POLICY_ID, COVERAGE, START, END, FORM_AMOUNT,
        REPAIR_AMOUNT, REPAIR_DATE, *location, *confirming, *statements, "C-01",
    )
    deductible_finding = _finding(
        "apply_deductible",
        f"Eligible amount is €{eligible:,} from the €{repair_amount:,} repair estimate less the €{deductible:,} policy deductible, with a minimum of €0.",
        REPAIR_AMOUNT, DEDUCTIBLE, "C-05",
    )
    return "covered", "automatic", calculation, [coverage_finding, deductible_finding], []


def _sources(citations, facts, clauses):
    return {ref: facts.get(ref, clauses.get(ref)) for ref in citations}


def _build(store, facts, clauses):
    decision, route, calculation, findings, signals = _derive(facts)
    citations = list(dict.fromkeys(ref for finding in findings for ref in finding["citations"]))
    if signals is None:   # evidence was too incomplete to assess fraud signals
        score, fraud_risk, signals = None, "unknown", []
    else:
        score = round(min(1.0, sum(signal["weight"] for signal in signals)), 2)
        fraud_risk = "high" if score >= FRAUD_THRESHOLD else "medium" if score >= MEDIUM_RISK else "low"
    return {
        "claim_id": store["claim_id"],
        "decision": decision,
        "route": route,
        "fraud_score": score,
        "fraud_risk": fraud_risk,
        "fraud_signals": signals,
        "eligible_amount_eur": calculation["eligible_amount_eur"] if calculation else None,
        "calculation": calculation,
        "citations": citations,
        "clause_ids": [ref for ref in citations if ref.startswith("C-")],
        "sources": _sources(citations, facts, clauses),
        "confidence": 1.0 if route == "automatic" else 0.0,
        "needs_human_review": route != "automatic",
        "explanation": " ".join(finding["text"] for finding in findings),
        "findings": findings,
    }


def audit_decision(store, candidate):
    """Check resolution and replay supported findings for a candidate decision."""
    validate_store(store)
    facts, clauses = _facts(store), clause_index(store)
    expected = _build(store, facts, clauses)
    issues = []
    if not isinstance(candidate, dict) or not isinstance(candidate.get("findings"), list):
        return {"citations_total": 0, "citations_resolved": 0, "findings_total": 0,
                "findings_supported": 0, "issues": ["Candidate decision lacks structured findings."]}
    citations = candidate.get("citations")
    if not isinstance(citations, list) or any(not isinstance(ref, str) for ref in citations):
        issues.append("The decision must provide a list of citation IDs.")
        citations = []
    available = facts.keys() | clauses.keys()
    unresolved = sorted(set(citations) - available)
    if unresolved:
        issues.append(f"Unresolved citations: {', '.join(unresolved)}")
    if len(set(citations)) != len(citations):
        issues.append("Duplicate IDs in the decision citations.")

    expected_by_rule = {finding["rule"]: finding for finding in expected["findings"]}
    supported = 0
    seen_rules = set()
    finding_refs = set()
    for finding in candidate["findings"]:
        if not isinstance(finding, dict) or not isinstance(finding.get("rule"), str):
            issues.append("Malformed decision finding.")
            continue
        rule = finding["rule"]
        refs = finding.get("citations")
        if not isinstance(refs, list) or any(not isinstance(ref, str) for ref in refs):
            issues.append(f"Malformed citations for {rule}.")
            continue
        refs_set = set(refs)
        finding_refs.update(refs_set)
        missing_refs = sorted(refs_set - available)
        if missing_refs:
            issues.append(f"Unresolved citations for {rule}: {', '.join(missing_refs)}")
        reference = expected_by_rule.get(rule)
        matches = (reference and finding.get("text") == reference["text"]
                   and refs_set == set(reference["citations"]) and len(refs) == len(refs_set))
        if not matches or rule in seen_rules:
            issues.append(f"Evidence or clauses do not support finding {rule}.")
        elif not all(supports_clause(ref, clauses) for ref in refs if ref.startswith("C-")):
            clause_ids = ", ".join(ref for ref in refs if ref.startswith("C-"))
            issues.append(f"Missing or incompatible policy wording for {rule}: {clause_ids}.")
        elif any(not facts[ref].get("source_ref") for ref in refs if ref in facts):
            issues.append(f"A fact supporting {rule} has no source reference.")
        else:
            supported += 1
        seen_rules.add(rule)

    if seen_rules != expected_by_rule.keys() or finding_refs != set(citations):
        issues.append("Decision findings and citations must cover every required conclusion.")
    for key in expected.keys() - {"findings", "citations"}:
        if key not in candidate or type(candidate[key]) is not type(expected[key]) or candidate[key] != expected[key]:
            issues.append(f"Decision field {key} does not match the evidence-backed result.")
    return {
        "citations_total": len(citations),
        "citations_resolved": sum(ref in available for ref in citations),
        "findings_total": len(candidate["findings"]),
        "findings_supported": supported,
        "issues": sorted(issues),
    }


def validate_decision(store, candidate):
    audit = audit_decision(store, candidate)
    if audit["issues"]:
        raise CitationError(audit)
    return candidate


def decide(validated_store):
    store = validate_store(validated_store)
    candidate = _build(store, _facts(store), clause_index(store))
    return validate_decision(store, candidate)
