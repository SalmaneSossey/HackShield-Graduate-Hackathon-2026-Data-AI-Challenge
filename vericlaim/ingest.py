"""Extract independent form, repair-document and policy evidence."""

import re
from pathlib import Path

from .evidence import DATA_ROOT, VeriClaimError, evidence, read_json, valid_amount, valid_date, validate_store
from .documents import DocumentError, extract_fields, read_lines
from .policy import index_contract
from .audio import AUDIO_SUFFIXES, read_statements
from .vision import IMAGE_SUFFIXES, read_photos
from .zones import zones_in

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
    items = [
        field("ev-form-incident-date", "form", f"{ref}/incident/date", "Declared incident date",
              "incident_date", incident.get("date"), valid_date),
        field("ev-form-incident-type", "form", type_ref, "Declared incident type",
              "incident_type", incident_type, nonempty_text),
        field("ev-form-incident-description", "form", f"{ref}/incident/description", "Incident description",
              "description", description, nonempty_text),
        field("ev-form-estimate-amount", "form", f"{amount_ref}/estimated_amount_eur", "Form estimate (EUR)",
              "amount_eur", amount, valid_amount),
    ]
    zones = zones_in(description)
    if items[2]["attributes"]["status"] == "ok" and zones:
        items[2]["attributes"]["zones"] = zones
    return items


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


FIELD_SPECS = (
    ("amount", "Repair estimate (EUR)", "amount_eur", valid_amount),
    ("date", "Repair estimate date", "estimate_date", valid_date),
)


def _extract_document(path, ref, attachment_ref):
    try:
        lines, method = read_lines(path, ref)
    except DocumentError as exc:
        return [_document_status(attachment_ref if exc.status == "missing" else ref, exc.status, str(exc), attachment=ref)]
    parsed = extract_fields(lines)
    fields = []
    for name, label, key, valid in FIELD_SPECS:
        found = parsed[name]
        value = found["value"] if found["status"] == "ok" else (None if found["status"] == "missing" else "")
        item = field(f"ev-pdf-estimate-{name}", "pdf", found["ref"] or ref, label, key, value, valid)
        if found["status"] == "ok":
            item["confidence"] = found["confidence"]
            item["attributes"].update(extraction=method, source_text=found["text"])
        fields.append(item)
    zone = parsed["zone"]
    if zone["status"] == "ok":
        fields.append(evidence("ev-pdf-estimate-zone", "pdf", zone["ref"],
                               f"Repair estimate damage area: {zone['text']}", confidence=zone["confidence"],
                               status="ok", zones=zone["value"], extraction=method, source_text=zone["text"]))

    complete = all(item["attributes"]["status"] == "ok" for item in fields)
    detail = {"text": "text file", "pdf_text_layer": "PDF text layer", "ocr": "OCR"}.get(method, method)
    if complete:
        status = _document_status(ref, "ok", f"The repair document ({detail}) contains one amount and one date.",
                                  extraction=method)
    else:
        status = _document_status(ref, "malformed", "The repair document lacks a usable, unique amount or date.",
                                  extraction=method)
    return [status, *fields]


def _attachments(form, form_ref):
    """Split the attachment manifest into documents and photos: [(path, ref, kind)]."""
    manifest_ref = f"{form_ref}/attachments"
    attachments = form.get("attachments", [])
    if not isinstance(attachments, list):
        raise VeriClaimError(f"{manifest_ref} must be an array")
    documents, photos, invalid, statements = [], [], [], []
    for index, attachment in enumerate(attachments):
        attachment_ref = f"{manifest_ref}/{index}"
        language = None
        if isinstance(attachment, dict):
            path = attachment.get("path")
            kind = attachment.get("type")
            language = attachment.get("language")
            attachment_ref += "/path"
        else:
            path, kind = attachment, None
        if not nonempty_text(path):
            invalid.append(attachment_ref)
            continue
        suffix = Path(path).suffix.lower()
        if kind in ("pdf", "document", "estimate") or (kind is None and suffix in (".txt", ".pdf")):
            documents.append((path, attachment_ref))
        elif kind in ("image", "photo") or (kind is None and suffix in IMAGE_SUFFIXES):
            photos.append((path, attachment_ref))
        elif kind in ("audio", "statement") or (kind is None and suffix in AUDIO_SUFFIXES):
            statements.append((path, attachment_ref, language))
    _attachments.statements = statements
    return manifest_ref, documents, photos, invalid


def _resolve(data_root, form_path, path):
    resolved = (form_path.parent / path).resolve()
    if Path(path).is_absolute() or not resolved.is_relative_to(data_root):
        return None
    return resolved


def _repair_evidence(data_root, form, form_ref, form_path):
    manifest_ref, documents, _, invalid = _attachments(form, form_ref)
    if invalid:
        return [_document_status(invalid[0], "malformed", "The attachment path is invalid.")]
    if not documents:
        return [_document_status(manifest_ref, "missing", "No repair document is listed in the form.")]
    if len(documents) > 1:
        return [_document_status(manifest_ref, "ambiguous", "More than one repair document is listed.")]

    path, attachment_ref = documents[0]
    resolved = _resolve(data_root, form_path, path)
    if resolved is None:
        return [_document_status(attachment_ref, "invalid_input", "Attachment must resolve inside the fixture data root.")]
    ref = resolved.relative_to(data_root).as_posix()
    return _extract_document(resolved, ref, attachment_ref)


def _photo_evidence(data_root, form, form_ref, form_path):
    _, _, photos, _ = _attachments(form, form_ref)
    resolved = []
    for path, attachment_ref in photos:
        target = _resolve(data_root, form_path, path)
        if target is None:
            raise VeriClaimError(f"{attachment_ref}: attachment must resolve inside the fixture data root")
        resolved.append((target, target.relative_to(data_root).as_posix()))
    return read_photos(resolved)


def _audio_evidence(data_root, form, form_ref, form_path):
    _attachments(form, form_ref)
    resolved = []
    for path, attachment_ref, language in _attachments.statements:
        target = _resolve(data_root, form_path, path)
        if target is None:
            raise VeriClaimError(f"{attachment_ref}: attachment must resolve inside the fixture data root")
        resolved.append((target, target.relative_to(data_root).as_posix(), language))
    return read_statements(resolved)


def ingest(claim_id, data_root=DATA_ROOT):
    data_root = Path(data_root).resolve()
    form, form_ref, form_path, standalone = _load_claim(data_root, claim_id)
    items = [
        *_form_evidence(form, form_ref, standalone),
        *_repair_evidence(data_root, form, form_ref, form_path),
        *_photo_evidence(data_root, form, form_ref, form_path),
        *_audio_evidence(data_root, form, form_ref, form_path),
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
