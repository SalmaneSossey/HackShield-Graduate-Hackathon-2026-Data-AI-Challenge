"""Extract independent form, repair-document and policy evidence."""

import re
from pathlib import Path

from .evidence import DATA_ROOT, VeriClaimError, evidence, read_json, valid_amount, valid_date, validate_store
from .policy import index_contract

CLAIMS = "synthetic-dataset/claims.json"
POLICIES = "synthetic-dataset/policies.json"
STANDALONE = "sample-claim/claim.json"
DOCUMENT_ID = "ev-pdf-estimate-document"


def nonempty_text(value):
    return isinstance(value, str) and bool(value.strip())


def field(evidence_id, source_type, ref, label, key, value, valid):
    if valid(value):
        rendered = ", ".join(value) if isinstance(value, list) else str(value)
        rendered = rendered or "none"
        punctuation = "" if rendered.endswith((".", "!", "?")) else "."
        return evidence(evidence_id, source_type, ref, f"{label}: {rendered}{punctuation}",
                        status="ok", **{key: value})
    status = "missing" if value is None else "malformed"
    return evidence(evidence_id, source_type, ref, f"{label} is {status}.",
                    confidence=0, status=status)


def _find_record(data_root, relative, identifier, value):
    records = read_json(data_root / relative)
    if not isinstance(records, list) or any(not isinstance(row, dict) for row in records):
        raise VeriClaimError(f"{relative} must contain an array of records")
    matches = [(row, f"{relative}#/{index}") for index, row in enumerate(records)
               if row.get(identifier) == value]
    if len(matches) > 1:
        raise VeriClaimError(f"Duplicate {identifier} {value} in {relative}")
    return matches[0] if matches else None


def _load_claim(data_root, claim_id):
    match = _find_record(data_root, CLAIMS, "claim_id", claim_id) if (data_root / CLAIMS).is_file() else None
    if match:
        form, ref = match
        return form, ref, data_root / CLAIMS, False
    standalone = data_root / STANDALONE
    if standalone.is_file():
        form = read_json(standalone)
        if isinstance(form, dict) and form.get("claim_id") == claim_id:
            return form, f"{STANDALONE}#", standalone, True
    raise VeriClaimError(f"Unknown claim ID: {claim_id}")


def _form_evidence(form, ref, standalone):
    incident = form.get("incident")
    if not isinstance(incident, dict):
        raise VeriClaimError(f"{ref}/incident must be an object")
    description = incident.get("description")
    incident_type = incident.get("type")
    type_ref = f"{ref}/incident/type"
    if standalone and incident_type is None and isinstance(description, str):
        # The standalone French fixture describes a lateral impact in prose.
        if re.match(r"choc\b", description.strip(), re.IGNORECASE):
            incident_type = "collision"
            type_ref = f"{ref}/incident/description"
    amount = incident.get("estimated_amount_eur") if standalone else form.get("estimated_amount_eur")
    amount_ref = f"{ref}/incident" if standalone else ref
    return [
        field("ev-form-incident-date", "form", f"{ref}/incident/date", "Declared incident date",
              "incident_date", incident.get("date"), valid_date),
        field("ev-form-incident-type", "form", type_ref, "Declared incident type",
              "incident_type", incident_type, nonempty_text),
        field("ev-form-incident-description", "form", f"{ref}/incident/description", "Incident description",
              "description", description, nonempty_text),
        field("ev-form-estimate-amount", "form", f"{amount_ref}/estimated_amount_eur", "Form estimate (EUR)",
              "amount_eur", amount, valid_amount),
    ]


def _policy_evidence(data_root, form, form_ref, standalone):
    if standalone:
        policy = form.get("policy")
        ref = f"{form_ref}/policy"
        id_ref = f"{ref}/policy_id"
        if not isinstance(policy, dict):
            policy = {}
        policy_id = policy.get("policy_id")
    else:
        policy_id = form.get("policy_id")
        id_ref = f"{form_ref}/policy_id"
        match = _find_record(data_root, POLICIES, "policy_id", policy_id) if nonempty_text(policy_id) else None
        policy, ref = match if match else ({}, f"{POLICIES}#")
    coverage = policy.get("coverage")
    if standalone and coverage == "dommages collision":
        coverage = ["collision_damage"]
    return [
        field("ev-form-policy-id", "form", id_ref, "Declared policy ID", "policy_id", policy_id, nonempty_text),
        field("ev-policy-coverage", "contract", f"{ref}/coverage", "Policy coverage", "coverage", coverage,
              lambda value: isinstance(value, list) and all(nonempty_text(item) for item in value)),
        field("ev-policy-effective-from", "contract", f"{ref}/effective_from", "Policy start date",
              "date", policy.get("effective_from"), valid_date),
        field("ev-policy-effective-to", "contract", f"{ref}/effective_to", "Policy end date",
              "date", policy.get("effective_to"), valid_date),
        field("ev-policy-deductible", "contract", f"{ref}/deductible_eur", "Policy deductible (EUR)",
              "amount_eur", policy.get("deductible_eur"), valid_amount),
    ]


def _document_status(ref, status, detail, **attributes):
    return evidence(DOCUMENT_ID, "pdf", ref, detail, status=status, **attributes)


def _extract_document(path, ref, attachment_ref):
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return [_document_status(attachment_ref, "missing", "The referenced repair document is missing.",
                                 attachment=ref)]
    except (OSError, UnicodeError):
        return [_document_status(attachment_ref, "unreadable", "The referenced repair document could not be read.",
                                 attachment=ref)]

    fields = []
    for suffix, header, label, key, pattern, convert, valid in (
        ("amount", "Montant total TTC", "Repair estimate (EUR)", "amount_eur", r"([0-9]+)\s+EUR", int, valid_amount),
        ("date", "Date du devis", "Repair estimate date", "estimate_date", r"(\d{4}-\d{2}-\d{2})", str, valid_date),
    ):
        lines = [(number, line) for number, line in enumerate(text.splitlines(), 1)
                 if line.partition(":")[0].strip() == header]
        field_ref = ref
        value = None if not lines else ""
        if len(lines) == 1:
            number, line = lines[0]
            field_ref = f"{ref}#L{number}"
            match = re.fullmatch(pattern, line.partition(":")[2].strip())
            if match:
                try:
                    value = convert(match[1])
                except ValueError:
                    value = ""
        fields.append(field(f"ev-pdf-estimate-{suffix}", "pdf", field_ref, label, key, value, valid))

    complete = all(item["attributes"]["status"] == "ok" for item in fields)
    if complete:
        status = _document_status(ref, "ok", "The repair document contains one amount and one date.")
    else:
        status = _document_status(ref, "malformed", "The repair document lacks a usable, unique amount or date.")
    return [status, *fields]


def _repair_evidence(data_root, form, form_ref, form_path):
    manifest_ref = f"{form_ref}/attachments"
    attachments = form.get("attachments", [])
    if not isinstance(attachments, list):
        raise VeriClaimError(f"{manifest_ref} must be an array")
    documents = []
    for index, attachment in enumerate(attachments):
        attachment_ref = f"{manifest_ref}/{index}"
        if isinstance(attachment, dict):
            path = attachment.get("path")
            kind = attachment.get("type")
            attachment_ref += "/path"
        else:
            path, kind = attachment, None
        if not nonempty_text(path):
            return [_document_status(attachment_ref, "malformed", "The attachment path is invalid.")]
        suffix = Path(path).suffix.lower()
        if kind in ("pdf", "document") or (kind is None and suffix in (".txt", ".pdf")):
            documents.append((path, attachment_ref))
    if not documents:
        return [_document_status(manifest_ref, "missing", "No repair document is listed in the form.")]
    if len(documents) > 1:
        return [_document_status(manifest_ref, "ambiguous", "More than one repair document is listed.")]

    path, attachment_ref = documents[0]
    resolved = (form_path.parent / path).resolve()
    if Path(path).is_absolute() or not resolved.is_relative_to(data_root):
        return [_document_status(attachment_ref, "invalid_input", "Attachment must resolve inside the fixture data root.")]
    ref = resolved.relative_to(data_root).as_posix()
    if resolved.suffix.lower() != ".txt":
        return [_document_status(attachment_ref, "unsupported", "Only the supplied text repair-document format is supported.",
                                 attachment=ref)]
    return _extract_document(resolved, ref, attachment_ref)


def ingest(claim_id, data_root=DATA_ROOT):
    data_root = Path(data_root).resolve()
    form, form_ref, form_path, standalone = _load_claim(data_root, claim_id)
    items = [
        *_form_evidence(form, form_ref, standalone),
        *_repair_evidence(data_root, form, form_ref, form_path),
        *_policy_evidence(data_root, form, form_ref, standalone),
        *index_contract(data_root),
    ]
    issues = [item["claim"] for item in items if item["attributes"].get("status", "ok") != "ok"]
    return validate_store({
        "claim_id": claim_id,
        "domain": form.get("domain", "auto"),
        "evidences": items,
        "fraud": {"score": 0, "signals": []},
        "consistency": {"status": "ambiguous" if issues else "consistent", "issues": issues},
    })
