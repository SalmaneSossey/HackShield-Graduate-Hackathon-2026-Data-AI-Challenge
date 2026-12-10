"""Construction and validation of the EvidenceStore boundary."""

import json
from collections import Counter
from datetime import date
from pathlib import Path

from jsonschema.validators import validator_for

ROOT = Path(__file__).resolve().parent.parent
DATA_ROOT = ROOT / "data"
SCHEMA_PATH = ROOT / "contracts" / "evidence-store.schema.json"


class VeriClaimError(ValueError):
    code = "invalid_input"


class EvidenceError(VeriClaimError):
    code = "schema_failure"


def _reject_constant(value):
    raise ValueError(f"Invalid JSON constant {value}")


def read_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"), parse_constant=_reject_constant)
    except (OSError, ValueError) as exc:
        raise VeriClaimError(f"Cannot read {path}: {exc}") from exc


def evidence(evidence_id, source_type, source_ref, claim, *, confidence=1.0, **attributes):
    return {
        "evidence_id": evidence_id,
        "source_type": source_type,
        "source_ref": source_ref,
        "claim": claim,
        "confidence": confidence,
        "attributes": attributes,
    }


def valid_date(value):
    if not isinstance(value, str):
        return False
    try:
        return date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def valid_amount(value):
    return type(value) is int and value >= 0


_schema = read_json(SCHEMA_PATH)
_validator_class = validator_for(_schema)
_validator_class.check_schema(_schema)
_validator = _validator_class(_schema)


def validate_store(store):
    error = next(_validator.iter_errors(store), None)
    if error:
        raise EvidenceError(f"{error.json_path}: {error.message}")
    counts = Counter(item["evidence_id"] for item in store["evidences"])
    duplicates = sorted(key for key, count in counts.items() if count > 1)
    if duplicates:
        raise EvidenceError(f"Duplicate evidence IDs: {', '.join(duplicates)}")
    return store
